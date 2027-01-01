from __future__ import annotations

import json
import logging
import os
from collections import Counter, defaultdict

import requests
from spotipy import Spotify

from core.cancellation import CancelCheck, check_cancelled
from core.paths import DATA_DIR
import lastfm.scrobble_history as scrobble_history
import listen_through.songs as songs_module
import playlists.duplicates as duplicates_module
import playlists.playlist_cache as playlist_cache_module
import spotify.rate_limit as spotify_rate_limit

logger = logging.getLogger(__name__)

# Transitions: songs that run into each other on an album should stay
# together, in order, when the list is shuffled. This suggests every pair of
# songs that sit next to each other on an album (track n and n + 1 of the
# same disc), with how often you've played them back to back as the hint to
# which ones matter, and the user confirms or rejects each one. A pair
# where only one song is in the list can be suggested too - joining it adds
# the other, but only because the user said so.
#
# The suggestions are worked out by find_pairs and saved here; the user's
# answers are saved with the other Listen Through choices (store.set_links),
# so suggesting again never loses them.
PAIRS_PATH = DATA_DIR / "listen_through_pairs.json"

JOIN = "join"
SPLIT = "split"

# A scrobble's timestamp is when the song started, so the next song started
# about one song-length later if it followed straight on. Allow a little
# early (a skipped outro) and more late (a pause, a gap on the album).
EARLY_MS = 20_000
LATE_MS = 90_000

# A neighbour that isn't in the list is only suggested when it was played
# straight after (or before) the song that is at least this many times.
MIN_TOGETHER_FOR_MISSING = 2
# The same for a neighbour before the song, whose length isn't known: any gap
# up to this long counts as "straight after", so it takes more times.
UNKNOWN_LENGTH_GAP_S = 600
MIN_TOGETHER_BEFORE = 3

ALBUM_TRACKS_INTERVAL = 0.5


def pair_id(a: dict, b: dict) -> str:
    """Identifies a pair by the two track IDs, first song first."""
    return f"{a['uri'].split(':')[-1]}>{b['uri'].split(':')[-1]}"


# --- Storage ------------------------------------------------------------------


def load() -> dict | None:
    """The saved suggestions: {"built_at", "pairs": [{"a", "b", "album",
    "together", "plays", "missing": None | "a" | "b"}]}, or None."""
    if not PAIRS_PATH.exists():
        return None
    try:
        return json.loads(PAIRS_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("pairs file unreadable", exc_info=True)
        return None


def _write(saved: dict) -> None:
    temp = PAIRS_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(saved))
    os.replace(temp, PAIRS_PATH)


def replace(saved: dict | None) -> None:
    """Swaps the saved suggestions for these (from another copy's export);
    None clears them."""
    if saved is None:
        PAIRS_PATH.unlink(missing_ok=True)
    else:
        _write(saved)


def stamp() -> int:
    try:
        return PAIRS_PATH.stat().st_mtime_ns
    except OSError:
        return 0


# --- Finding pairs -----------------------------------------------------------


def _lastfm_keys(track: dict) -> list[tuple[str, str]]:
    """The (artist, title) Last.fm might list this track under - the first
    artist, then the first two joined with ", ", and so on (see
    songs.plays_for), so a name with a comma in it is found without
    splitting the joined text."""
    name = (track.get("name") or "").strip().casefold()
    artists = track.get("artist_names") or [track.get("artists") or ""]
    return [(", ".join(artists[:end]).strip().casefold(), name) for end in range(1, len(artists) + 1)]


def _followers(songs: list[dict]) -> tuple[Counter, Counter]:
    """How often songs were played straight after each other, from the
    scrobbles, as two counters keyed by ((artist, title), (artist, title)):

    - the first from songs in the list, counted when the next scrobble
      started about one song-length later (see EARLY_MS and LATE_MS);
    - the second from songs not in the list that were followed by one in it.
      Their length isn't known, so any gap up to UNKNOWN_LENGTH_GAP_S counts,
      which is why it's trusted less (see MIN_TOGETHER_BEFORE)."""
    duration_by_key: dict[tuple[str, str], int] = {}
    keys_in_list: set[tuple[str, str]] = set()
    for track in songs:
        for key in _lastfm_keys(track):
            keys_in_list.add(key)
            if track.get("duration_ms"):
                duration_by_key.setdefault(key, track["duration_ms"])
    plays = [
        ((artist.strip().casefold(), name.strip().casefold()), stamp_)
        for stamp_, artist, name in scrobble_history.plays_in_order()
    ]
    together: Counter = Counter()
    before: Counter = Counter()
    for (key, started), (following, next_started) in zip(plays, plays[1:]):
        if key == following:
            continue
        gap_s = next_started - started
        duration = duration_by_key.get(key)
        if duration is not None:
            if duration - EARLY_MS <= gap_s * 1000 <= duration + LATE_MS:
                together[(key, following)] += 1
        elif key not in keys_in_list and following in keys_in_list and key[0] == following[0]:
            if 0 < gap_s <= UNKNOWN_LENGTH_GAP_S:
                before[(key, following)] += 1
    return together, before


def _album_info(track: dict) -> dict:
    return {
        "id": track["album_id"],
        "name": track["album"],
        "album_type": track.get("album_type"),
        "total_tracks": track.get("album_total_tracks"),
        "release_date": track.get("release_date"),
    }


def _fetch_album_tracks(sp: Spotify, album: dict, cancel_check: CancelCheck | None) -> list[dict]:
    tracks = []
    results = songs_module.retry_network(lambda: sp.album_tracks(album["id"], limit=50))
    while results:
        for item in results["items"]:
            if item and item.get("uri"):
                tracks.append(
                    songs_module.compact(playlist_cache_module.track_dict({**item, "album": album}, None))
                )
        check_cancelled(cancel_check)
        results = songs_module.retry_network(lambda results=results: sp.next(results)) if results.get("next") else None
    return tracks


def find_pairs(sp: Spotify, songs: list[dict], cancel_check: CancelCheck | None = None) -> dict:
    """Works out the suggested pairs from the song list and saves them.
    Returns {"both", "missing", "albums_looked_up"} counts."""
    logger.info("syncing your scrobbles to see what you play back to back")
    scrobble_history.sync(cancel_check)
    check_cancelled(cancel_check)
    together, before = _followers(songs)
    plays_index = songs_module.plays_index()

    def times_together(first: dict, second: dict) -> int:
        return sum(
            together.get((a, b), 0) for a in _lastfm_keys(first) for b in _lastfm_keys(second)
        )

    in_list = {t["uri"] for t in songs}
    keys_in_list = {key for t in songs for key in _lastfm_keys(t)}
    song_keys_in_list = {songs_module.song_key(t) for t in songs}

    by_position: dict[tuple, dict] = {}
    for track in songs:
        if track.get("album_id") and track.get("track_number") and (track.get("album_total_tracks") or 1) > 1:
            by_position[(track["album_id"], track.get("disc_number") or 1, track["track_number"])] = track

    pairs: list[dict] = []
    for (album_id, disc, number), first in by_position.items():
        second = by_position.get((album_id, disc, number + 1))
        if second is not None:
            pairs.append(
                {
                    "a": first,
                    "b": second,
                    "album": first["album"],
                    "together": times_together(first, second),
                    "plays": first.get("plays") or 0,
                    "missing": None,
                }
            )
    both = len(pairs)

    # Songs played straight before or after something by the same artist that
    # isn't in the list - the neighbour on the album might be it.
    wanted: dict[str, list[tuple[str, tuple[str, str], int]]] = defaultdict(list)
    track_by_key = {key: t for t in songs for key in _lastfm_keys(t)}
    for (first_key, second_key), times in together.items():
        if times >= MIN_TOGETHER_FOR_MISSING and first_key in track_by_key:
            if second_key not in keys_in_list and first_key[0] == second_key[0]:
                wanted[track_by_key[first_key]["uri"]].append(("after", second_key, times))
    for (earlier_key, later_key), times in before.items():
        if times >= MIN_TOGETHER_BEFORE and later_key in track_by_key:
            wanted[track_by_key[later_key]["uri"]].append(("before", earlier_key, times))

    albums_to_look_up: dict[str, dict] = {}
    for uri in wanted:
        track = next(t for t in songs if t["uri"] == uri)
        if track.get("album_id") and track.get("track_number"):
            albums_to_look_up[track["album_id"]] = _album_info(track)

    sp = spotify_rate_limit.throttled(sp, cancel_check, min_interval=ALBUM_TRACKS_INTERVAL)
    album_tracks: dict[str, list[dict]] = {}
    for done, (album_id, album) in enumerate(albums_to_look_up.items(), 1):
        try:
            album_tracks[album_id] = _fetch_album_tracks(sp, album, cancel_check)
        except requests.exceptions.RequestException:
            logger.warning("couldn't look up album %s, its pairs are left out", album["name"])
        logger.info(
            "looked up %d/%d albums",
            done,
            len(albums_to_look_up),
            extra={"progress": {"id": "albums", "name": "Albums", "current": done, "total": len(albums_to_look_up)}},
        )

    songs_by_uri = {t["uri"]: t for t in songs}
    for uri, played in wanted.items():
        listed = songs_by_uri[uri]
        neighbours = {
            t["track_number"]: t
            for t in album_tracks.get(listed["album_id"], [])
            if (t.get("disc_number") or 1) == (listed.get("disc_number") or 1)
        }
        for direction, (_, played_name), times in played:
            neighbour = neighbours.get(listed["track_number"] + (1 if direction == "after" else -1))
            if neighbour is None or neighbour["uri"] in in_list:
                continue
            if songs_module.song_key(neighbour) in song_keys_in_list:
                continue  # that song is in the list as another release
            if duplicates_module._release_title(neighbour["name"]) != duplicates_module._release_title(played_name):
                continue
            neighbour["plays"] = songs_module.plays_for(neighbour, plays_index)
            first, second = (listed, neighbour) if direction == "after" else (neighbour, listed)
            pairs.append(
                {
                    "a": first,
                    "b": second,
                    "album": listed["album"],
                    "together": times,
                    "plays": first.get("plays") or 0,
                    "missing": "b" if direction == "after" else "a",
                }
            )
            break

    saved = {
        "built_at": songs_module.now(),
        "pairs": pairs,
    }
    _write(saved)
    logger.info("suggested %d pairs (%d need a song added)", len(pairs), len(pairs) - both)
    return {"both": both, "missing": len(pairs) - both, "albums_looked_up": len(albums_to_look_up)}


# --- Using the answers ----------------------------------------------------------


def current(saved: dict | None, links: dict[str, str], songs: list[dict]) -> list[dict]:
    """The saved suggestions that still apply to the song list as it is now
    (the song they're about is still in it), each with the user's answer:
    [{"id", "a", "b", "album", "together", "plays", "missing", "answer"}],
    answer being "join", "split" or None."""
    if not saved:
        return []
    in_list = {t["uri"] for t in songs}
    current_pairs = []
    for pair in saved["pairs"]:
        present = [pair[side] for side in ("a", "b") if pair["missing"] != side]
        if all(t["uri"] in in_list for t in present):
            pid = pair_id(pair["a"], pair["b"])
            missing = pair["missing"]
            if missing and pair[missing]["uri"] in in_list:
                missing = None  # added to the list by hand since
            current_pairs.append({**pair, "missing": missing, "id": pid, "answer": links.get(pid)})
    return current_pairs


def _position(track: dict) -> tuple | None:
    if not (track.get("album_id") and track.get("track_number")):
        return None
    return (track["album_id"], track.get("disc_number") or 1, track["track_number"])


def neighbours(track: dict, songs: list[dict]) -> list[dict]:
    """The pairs track makes with the songs either side of it on its album
    that are in songs: [{"a", "b", ...}] in the saved pairs' shape, track
    first or second."""
    here = _position(track)
    if here is None:
        return []
    by_position = {_position(t): t for t in songs if t["uri"] != track["uri"] and _position(t)}
    album_id, disc, number = here
    pairs = []
    before = by_position.get((album_id, disc, number - 1))
    after = by_position.get((album_id, disc, number + 1))
    for first, second in ((before, track), (track, after)):
        if first is not None and second is not None:
            pairs.append(
                {"a": first, "b": second, "album": track["album"], "together": 0,
                 "plays": first.get("plays") or 0, "missing": None, "added": True}
            )
    return pairs


def with_added(saved: dict | None, added: list[dict], songs: list[dict]) -> dict | None:
    """The saved suggestions plus the pairs the songs added by hand make with
    their album neighbours in songs (which are kept even when Find
    transitions is run again, as they're worked out here each time)."""
    extra = [pair for track in added for pair in neighbours(track, songs)]
    if not extra:
        return saved
    pairs = list(saved["pairs"]) if saved else []
    seen = {pair_id(p["a"], p["b"]) for p in pairs}
    for pair in extra:
        pid = pair_id(pair["a"], pair["b"])
        if pid not in seen:
            seen.add(pid)
            pairs.append(pair)
    return {**(saved or {"built_at": None}), "pairs": pairs}


def missing_songs(pairs: list[dict]) -> list[dict]:
    """The songs to add to the list for the joined pairs that need one."""
    wanted: dict[str, dict] = {}
    for pair in pairs:
        if pair["answer"] == JOIN and pair["missing"]:
            wanted.setdefault(pair[pair["missing"]]["uri"], pair[pair["missing"]])
    return list(wanted.values())


def chains(pairs: list[dict]) -> list[list[dict]]:
    """The joined pairs strung together into runs of songs that stay in order:
    pairs A-B and B-C make the chain A, B, C."""
    after = {p["a"]["uri"]: p["b"] for p in pairs if p["answer"] == JOIN}
    firsts = {p["a"]["uri"]: p["a"] for p in pairs if p["answer"] == JOIN}
    followed = {t["uri"] for t in after.values()}
    result = []
    for uri, first in firsts.items():
        if uri in followed:
            continue
        run = [first]
        while run[-1]["uri"] in after and len(run) < 1000:
            run.append(after[run[-1]["uri"]])
        result.append(run)
    return result


def summary(pairs: list[dict], runs: list[list[dict]]) -> dict:
    return {
        "pairs": len(pairs),
        "played": sum(1 for p in pairs if p["together"]),
        "needs_song": sum(1 for p in pairs if p["missing"]),
        "joined": sum(1 for p in pairs if p["answer"] == JOIN),
        "split": sum(1 for p in pairs if p["answer"] == SPLIT),
        "undecided": sum(1 for p in pairs if p["answer"] is None),
        "chains": len(runs),
        "added": len(missing_songs(pairs)),
    }
