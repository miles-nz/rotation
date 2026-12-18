from __future__ import annotations

import json
import logging
import os
import random
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone

from spotipy import Spotify

from core.cancellation import CancelCheck, check_cancelled
from core.paths import DATA_DIR
import lastfm.scrobble_history as scrobble_history
import listen_through.songs as songs_module
import playlists.duplicates as duplicates_module
import playlists.playlist_reorder as playlist_reorder_module

logger = logging.getLogger(__name__)

# A started listen-through: the whole song list in its shuffled order, fixed
# from the start (a Spotify playlist holds at most 10,000 songs, so the app
# keeps the order and only ever puts the next UP_NEXT_SIZE in a playlist).
#
# {"started_at": unix seconds, "playlist_id", "playlist_name",
#  "songs": [{uri, name, artists, artist_names, album, duration_ms, unit}],
#  "put_back": [uri, ...], "marked_played": {uri: unix seconds marked},
#  "updated_at": unix seconds | None, "update_error": str | None}
#
# "unit" numbers the runs of songs that stay together (joined transitions);
# a song on its own is a unit of one. What's been heard and skipped isn't
# stored - it's worked out from the scrobbles each time, so a scrobble that
# reaches Last.fm late still counts.
RUN_PATH = DATA_DIR / "listen_through_run.json"

UP_NEXT_SIZE = 500
PLAYLIST_NAME = "Listen Through: up next"
PLAYLIST_DESCRIPTION = "The next songs in your listen-through, kept up to date by Rotation."

# A song you haven't heard counts as skipped once SKIP_HEARD of the
# SKIP_WINDOW songs after it have been heard.
SKIP_WINDOW = 10
SKIP_HEARD = 5

# Playing a song this many (or more) songs past the next one still due counts
# as playing it out of order; ahead is counted over at most JUMP_SCAN songs.
JUMP_MIN = 10
JUMP_SCAN = 2000

BATCH_SIZE = 100  # most songs one playlist call takes

_write_lock = threading.Lock()
_update_lock = threading.Lock()
_last_attempt = 0.0  # when update_in_background last started one


# --- Storage ------------------------------------------------------------------


def load() -> dict | None:
    if not RUN_PATH.exists():
        return None
    try:
        return json.loads(RUN_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("listen-through run file unreadable", exc_info=True)
        return None


def _save(run: dict) -> None:
    temp = RUN_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(run))
    os.replace(temp, RUN_PATH)


def _change(change) -> dict | None:
    """Applies change(run) to the saved run, under a lock, and saves it."""
    with _write_lock:
        run = load()
        if run is None:
            return None
        change(run)
        _save(run)
        return run


def replace(run: dict) -> None:
    """Puts a listen-through back from a backup (see transfer)."""
    with _write_lock:
        _save({"put_back": [], "updated_at": None, "update_error": None, **run})


def end() -> None:
    """Forgets the listen-through. The up next playlist is left as it is."""
    with _write_lock:
        if RUN_PATH.exists():
            RUN_PATH.unlink()


def put_back(uris: list[str]) -> None:
    """Puts skipped songs back: they return to up next and aren't counted as
    skipped again."""

    def change(run: dict) -> None:
        run["put_back"] = sorted(set(run["put_back"]) | set(uris))

    _change(change)


def mark_played(uris: list[str]) -> int:
    """Counts songs as heard without a scrobble, for ones you did play that
    Last.fm recorded under another name or not at all. A scrobble that does
    match later still gives the song its real time. Returns how many were
    newly marked."""
    now = int(time.time())
    added: list[str] = []

    def change(run: dict) -> None:
        marked = run.setdefault("marked_played", {})
        for uri in uris:
            if uri not in marked:
                marked[uri] = now
                added.append(uri)

    _change(change)
    return len(added)


class AlreadyIn(Exception):
    """The song (or the same title by the same artist) is in the order."""

    def __init__(self, song: dict, heard: bool):
        super().__init__(song["name"])
        self.song = song
        self.heard = heard


def _first_artist(track: dict) -> str:
    return ((track.get("artist_names") or [track.get("artists") or ""])[0]).casefold()


def add_song(track: dict, rng: random.Random | None = None) -> dict | None:
    """Puts a song into the order at a random place among the songs still to
    come (never inside a joined run, and away from its own artist where it
    can be). Raises AlreadyIn if it's there already. Returns {"ahead": how
    many songs are still to come before it} - or None with no listen-through."""
    rng = rng or random.Random()
    new_keys = set(_keys(track))
    result: dict = {}

    def change(run: dict) -> None:
        songs = run["songs"]
        state = progress(run)
        heard = set(state["heard"])
        for song in songs:
            if song["uri"] == track["uri"] or new_keys & set(_keys(song)):
                raise AlreadyIn(song, song["uri"] in heard)

        start_at = state["up_next"][0] if state["up_next"] else len(songs)
        places = [
            k for k in range(start_at, len(songs) + 1)
            if k == 0 or k == len(songs) or songs[k - 1]["unit"] != songs[k]["unit"]
        ] or [len(songs)]
        artist = _first_artist(track)

        def clashes(k: int) -> bool:
            return any(0 <= j < len(songs) and _first_artist(songs[j]) == artist for j in (k - 1, k))

        place = rng.choice(places)
        for _ in range(30):
            if not clashes(place):
                break
            place = rng.choice(places)

        songs.insert(
            place,
            {
                **{k: track.get(k) for k in ("uri", "name", "artists", "artist_names", "album", "duration_ms")},
                "unit": max((s["unit"] for s in songs), default=-1) + 1,
            },
        )
        out = set(state["skipped"]) | {i for i, s in enumerate(songs[:place]) if s["uri"] in heard}
        result["ahead"] = sum(1 for i in range(start_at, place) if i not in out)

    run = _change(change)
    return result if run is not None else None


def rebuild(songs: list[dict], chains: list[list[dict]], rng: random.Random | None = None) -> dict | None:
    """Applies a changed song list to the listen-through under way without
    losing progress. The songs heard or skipped so far stay where they are,
    first in the order (the skipped ones stay skipped, wherever they end
    up); everything still to come is replaced by the songs in the new list
    that aren't among them, shuffled again with the new joins - songs put
    back first, then the rest.

    Returns counts for a message, or None with no listen-through."""
    rng = rng or random.Random()
    result: dict = {}

    def change(run: dict) -> None:
        old = run["songs"]
        state = progress(run)
        heard_uris = set(state["heard"])
        skipped = set(state["skipped"])
        done = [song for i, song in enumerate(old) if song["uri"] in heard_uris or i in skipped]
        done_uris = {song["uri"] for song in done}
        done_keys = {key for song in done for key in _keys(song)}
        old_to_come = {song["uri"] for song in old if song["uri"] not in done_uris}

        to_come = [t for t in songs if t["uri"] not in done_uris and not done_keys & set(_keys(t))]
        put_back = [t for t in to_come if t["uri"] in set(run["put_back"])]
        rest = [t for t in to_come if t["uri"] not in {p["uri"] for p in put_back}]
        order = [
            {**{k: t.get(k) for k in ("uri", "name", "artists", "artist_names", "album", "duration_ms")}, "unit": None}
            for t in put_back
        ] + shuffle(rest, chains, rng)

        # Units are numbered again from 0, a new one at each change of unit
        # (a put-back song, with none, is a unit of its own).
        renumbered: list[dict] = []
        unit = -1
        for group in (done, order):
            previous = None
            for song in group:
                if song["unit"] is None or song["unit"] != previous:
                    unit += 1
                previous = song["unit"]
                renumbered.append({**song, "unit": unit})

        run["songs"] = renumbered
        run["kept_skipped"] = sorted(
            {song["uri"] for i, song in enumerate(old) if i in skipped} | set(run.get("kept_skipped", []))
        )
        new_to_come = {t["uri"] for t in to_come}
        result.update(
            heard=len(heard_uris & done_uris),
            skipped=len(done) - len(heard_uris & done_uris),
            to_come=len(to_come),
            new=len(new_to_come - old_to_come),
            gone=len(old_to_come - new_to_come),
        )

    run = _change(change)
    return result if run is not None else None


# --- Starting -------------------------------------------------------------------


def shuffle(songs: list[dict], chains: list[list[dict]], rng: random.Random) -> list[dict]:
    """The songs in a shuffled order with each artist's songs spread apart
    (Smart Shuffle's "spread artists"), each chain kept together in order.
    Returns the songs, each with "unit" numbering what stays together."""
    by_uri = {t["uri"]: t for t in songs}
    units: list[list[dict]] = []
    chained: set[str] = set()
    for chain in chains:
        present = [by_uri[t["uri"]] for t in chain if t["uri"] in by_uri and t["uri"] not in chained]
        if present:
            units.append(present)
            chained.update(t["uri"] for t in present)
    units.extend([t] for t in songs if t["uri"] not in chained)

    # Each unit goes in as its first song, so a run lands where its first
    # artist is spread to. The artist is the first one credited, so a song
    # with a featured artist counts as its main artist's ("Flume" and
    # "Flume, Tove Lo" are kept apart).
    order = playlist_reorder_module._shuffle_spread_artists(
        [{**unit[0], "artist_id": _first_artist(unit[0])} for unit in units], rng
    )
    shuffled = []
    for number, index in enumerate(order):
        for track in units[index]:
            shuffled.append(
                {
                    **{k: track.get(k) for k in ("uri", "name", "artists", "artist_names", "album", "duration_ms")},
                    "unit": number,
                }
            )
    return shuffled


def start(sp: Spotify, songs: list[dict], chains: list[list[dict]], create_playlist=None) -> dict:
    """Shuffles the song list, saves the order and makes the up next
    playlist. create_playlist(sp) -> playlist id makes the playlist; by
    default a new private one called PLAYLIST_NAME."""
    if load() is not None:
        raise RuntimeError("A listen-through has already been started.")
    order = shuffle(songs, chains, random.Random())
    if create_playlist is None:
        playlist = sp.current_user_playlist_create(PLAYLIST_NAME, public=False, description=PLAYLIST_DESCRIPTION)
        playlist_id, playlist_name = playlist["id"], playlist.get("name") or PLAYLIST_NAME
        logger.info("created the up next playlist")
    else:
        playlist_id, playlist_name = create_playlist(sp), PLAYLIST_NAME
    run = {
        "started_at": int(time.time()),
        "playlist_id": playlist_id,
        "playlist_name": playlist_name,
        "songs": order,
        "put_back": [],
        "updated_at": None,
        "update_error": None,
    }
    with _write_lock:
        _save(run)
    logger.info("saved the order of %d songs", len(order))
    update(sp, sync=False)
    return run


# --- Progress --------------------------------------------------------------------


def _fold(text: str) -> str:
    """text lowercased with accents and curly quotes flattened, so "Andres"
    on Spotify matches "Andrés" on Last.fm."""
    text = unicodedata.normalize("NFKD", text.replace("\u2019", "'").replace("\u2018", "'"))
    return "".join(c for c in text if not unicodedata.combining(c)).strip().casefold()


def _loose(text: str) -> str:
    """text folded and stripped to its letters and numbers ("&" read as
    "and"), so "L.A.B." matches "l.a.b" and "Jay-Z" matches "Jay Z". Text with
    neither (a song called "?") is left as it is."""
    folded = _fold(text)
    return "".join(c for c in folded.replace("&", "and") if c.isalnum()) or folded


def _key(artist: str, name: str) -> tuple[str, str]:
    return (_loose(artist), _loose(duplicates_module._release_title(name)))


def _keys(track: dict) -> list[tuple[str, str]]:
    """How a scrobble of this song could be named: each run of its first
    artists joined with ", " (so an artist whose name has a comma is matched
    whole - see songs.plays_for) with the title as releases are matched."""
    name = track.get("name") or ""
    artists = track.get("artist_names") or [track.get("artists") or ""]
    return [_key(", ".join(artists[:end]), name) for end in range(1, len(artists) + 1)]


# Last.fm and Spotify often name the same song a little differently. When a
# scrobble matches no song exactly (see _key), it's matched on looser terms:
# the same words in the title, in the same order, ignoring a trailing "(Radio
# Edit)" style label, by an artist whose name's words are within the other's.
_VERSION_LABEL_RE = re.compile(
    r"\s*\(\s*(radio|single|album)\s+(edit|version)\s*\)\s*$"
)


def _words(text: str) -> frozenset[str]:
    """The words in text, folded, with "&" read as "and"."""
    return frozenset(re.findall(r"[^\W_]+", _fold(text).replace("&", " and ")))


def _title_words(name: str) -> tuple[str, ...]:
    """The title's words, in order, with a trailing radio edit / single / album
    version label dropped: "Wandering Eye (Radio Edit)" and "Wandering Eye"
    give the same words, "Soul & <3" and "<3 & Soul" don't. Empty for a title
    with no letters or numbers, which is never matched this way."""
    title = _VERSION_LABEL_RE.sub("", duplicates_module._release_title(name))
    return tuple(re.findall(r"[^\W_]+", _fold(title).replace("&", " and ")))


def _artist_words(track: dict) -> list[frozenset[str]]:
    """The words in each run of a song's first artists (see _keys)."""
    artists = track.get("artist_names") or [track.get("artists") or ""]
    return [_words(", ".join(artists[:end])) for end in range(1, len(artists) + 1)]


def _same_artist(a: frozenset[str], b: frozenset[str]) -> bool:
    """Whether one artist's words are all within the other's ("Hall and
    Oates" within "Daryl Hall and John Oates"), apart from "and" itself."""
    a, b = a - {"and"}, b - {"and"}
    return bool(a and b) and (a <= b or b <= a)


def progress(run: dict, events: dict | None = None) -> dict:
    """Where the listen-through stands, from the scrobbles stored since it
    started (sync them first for an up-to-date answer):

    {"heard": {uri: unix seconds first heard}, "skipped": [index, ...],
     "unavailable": [index, ...] (can't be played in your market),
     "up_next": [index, ...], "last": index | None, "last_at": seconds,
     "counts": {"total", "heard", "skipped", "unavailable", "left"}}

    Indexes are into run["songs"]. A song counts as heard the first time
    it's scrobbled after the start, from anywhere; when two songs in the list
    match the same scrobble (the same title by the same artist), the earlier
    one in the order not yet heard - and not already passed over - takes it.

    Pass an events dict to also have it filled with how the songs were played
    (see activity)."""
    songs = run["songs"]
    index: dict[tuple[str, str], list[int]] = {}
    for i, track in enumerate(songs):
        for key in _keys(track):
            index.setdefault(key, []).append(i)

    unavailable = set(run.get("unavailable", []))
    kept_skipped = set(run.get("kept_skipped", []))  # skipped before the list was changed
    put_back = set(run["put_back"])
    marked_played: dict[str, int] = run.get("marked_played", {})
    heard_at: dict[int, int] = {}

    def passed_over(i: int) -> bool:
        """Whether song i is already out of play, given what's been heard so far."""
        uri = songs[i]["uri"]
        if uri in unavailable:
            return True
        if uri in put_back:
            return False
        if uri in kept_skipped:
            return True
        after = range(i + 1, min(i + 1 + SKIP_WINDOW, len(songs)))
        return sum(1 for j in after if j in heard_at) >= SKIP_HEARD

    loose_index: dict[tuple[str, ...], list[tuple[int, list[frozenset[str]]]]] | None = None

    def loose_candidates(scrobble: dict) -> list[int]:
        """Songs a scrobble matches on looser terms (see _title_words),
        built the first time a scrobble matches nothing exactly."""
        nonlocal loose_index
        if loose_index is None:
            loose_index = {}
            for i, track in enumerate(songs):
                words = _title_words(track.get("name") or "")
                if words:
                    loose_index.setdefault(words, []).append((i, _artist_words(track)))
        words = _title_words(scrobble["name"])
        if not words:
            return []
        artist = _words(scrobble["artist"])
        return [i for i, runs in loose_index.get(words, []) if any(_same_artist(artist, run) for run in runs)]

    front = 0  # the first song still due: not heard, not passed over
    last, last_at = None, 0
    for scrobble in scrobble_history.scrobbles_between(run["started_at"], int(time.time()) + 3600):
        candidates = index.get(_key(scrobble["artist"], scrobble["name"])) or loose_candidates(scrobble)
        if not candidates:
            if events is not None:
                events["outside"].append(scrobble)
            continue
        unheard = [i for i in candidates if i not in heard_at]
        if not unheard:
            # Every copy named exactly like this has been heard; another
            # edition of the song ("Mr Saxobeat" and its "- Radio Edit") may
            # still be waiting, and this play is its turn.
            unheard = [i for i in loose_candidates(scrobble) if i not in heard_at]
        # Of two copies of a song in the order, the one you're playing is the
        # one that was still coming up - not one already passed over.
        hit = next((i for i in unheard if not passed_over(i)), unheard[0] if unheard else None)
        if hit is None:
            hit = candidates[0]  # heard again
            if events is not None:
                events["order"].append({"index": hit, "timestamp": scrobble["timestamp"], "kind": "again", "ahead": 0})
        else:
            if events is not None:
                while front < len(songs) and (front in heard_at or passed_over(front)):
                    front += 1
                if hit < front:
                    kind, ahead = "back", 0
                else:
                    kind = "ahead"
                    ahead = sum(
                        1 for i in range(front, min(hit, front + JUMP_SCAN)) if i not in heard_at and not passed_over(i)
                    )
                events["order"].append({"index": hit, "timestamp": scrobble["timestamp"], "kind": kind, "ahead": ahead})
            heard_at[hit] = scrobble["timestamp"]
        if scrobble["timestamp"] >= last_at:
            last, last_at = hit, scrobble["timestamp"]

    # Songs marked as played by hand count as heard from when they were
    # marked, unless a scrobble matched them above.
    for i, track in enumerate(songs):
        if i not in heard_at and track["uri"] in marked_played:
            heard_at[i] = marked_played[track["uri"]]

    skipped = []
    unplayable = []
    for i, track in enumerate(songs):
        if i in heard_at:
            continue
        if track["uri"] in unavailable:
            unplayable.append(i)  # can't be played where you are: not a skip
            continue
        if track["uri"] in put_back:
            continue
        if track["uri"] in kept_skipped:
            skipped.append(i)
            continue
        after = range(i + 1, min(i + 1 + SKIP_WINDOW, len(songs)))
        if sum(1 for j in after if j in heard_at) >= SKIP_HEARD:
            skipped.append(i)

    out = set(heard_at) | set(skipped) | set(unplayable)
    up_next: list[int] = []
    unit_members: list[int] = []
    current_unit = None
    for i, track in enumerate(songs + [{"unit": None}]):
        if track["unit"] != current_unit:
            if unit_members:
                if up_next and len(up_next) + len(unit_members) > UP_NEXT_SIZE:
                    break
                up_next.extend(unit_members)
                if len(up_next) >= UP_NEXT_SIZE:
                    break
            unit_members, current_unit = [], track["unit"]
        if i < len(songs) and i not in out:
            unit_members.append(i)

    return {
        "heard": {songs[i]["uri"]: at for i, at in heard_at.items()},
        "skipped": skipped,
        "unavailable": unplayable,
        "up_next": up_next,
        "last": last,
        "last_at": last_at,
        "counts": {
            "total": len(songs),
            "heard": len(heard_at),
            "skipped": len(skipped),
            "unavailable": len(unplayable),
            "left": len(songs) - len(heard_at) - len(skipped) - len(unplayable),
        },
    }


_first_cache: tuple | None = None


def _first_index() -> dict[tuple[str, str], int]:
    """The first scrobble of every track in the history, by how scrobbles are
    matched. Building it folds every track's name, so it's kept until the
    stored history changes."""
    global _first_cache
    try:
        stamp = scrobble_history._PATH.stat().st_mtime_ns
    except OSError:
        return {}
    if _first_cache is None or _first_cache[0] != stamp:
        first: dict[tuple[str, str], int] = {}
        for artist, name, timestamp in scrobble_history.first_plays():
            key = _key(artist, name)
            if key not in first or timestamp < first[key]:
                first[key] = timestamp
        _first_cache = (stamp, first)
    return _first_cache[1]


def first_scrobbled(songs: list[dict]) -> dict[str, int]:
    """When each song was first scrobbled on Last.fm, all time, as
    {uri: unix seconds} - matched as scrobbles are in progress(). A song never
    scrobbled (or not in the stored history) is left out."""
    first = _first_index()
    found = {}
    for song in songs:
        times = [first[key] for key in _keys(song) if key in first]
        if times:
            found[song["uri"]] = min(times)
    return found


def activity(run: dict) -> tuple[dict, dict]:
    """(progress, events) for the views of how the listen-through went:
    events["outside"] is the scrobbles since the start that match no song in
    the order, and events["order"] is each song's first play as
    {"index", "timestamp", "kind", "ahead"} - kind "ahead" (ahead = songs
    still due that were passed over to get to it), "back" (a song already
    passed over) - plus a "again" entry for each play of a song already
    heard."""
    events: dict = {"outside": [], "order": []}
    return progress(run, events), events


# --- Keeping up next up to date ---------------------------------------------------


def _playlist_uris(sp: Spotify, playlist_id: str) -> list[str]:
    uris = []
    results = sp.playlist_items(playlist_id, fields="items(item(uri),track(uri)),next", limit=100)
    while results:
        for entry in results.get("items") or []:
            track = entry.get("item") or entry.get("track") or {}
            if track.get("uri"):
                uris.append(track["uri"])
        results = sp.next(results) if results.get("next") else None
    return uris


def _entry_uri(entry: dict) -> tuple[str, dict]:
    track = entry.get("item") or entry.get("track") or {}
    # A song swapped for another release in your market keeps the uri it was added by here.
    return (track.get("linked_from") or {}).get("uri") or track.get("uri") or "", track


def _unavailable_in_playlist(sp: Spotify, playlist_id: str, current: list[str]) -> tuple[set[str], set[str]]:
    """(can't be played here, can be played here) of the songs in the
    playlist, as Spotify sees them for your market: songs it marks
    unplayable, and songs it leaves out when asked for your market."""
    playable: set[str] = set()
    unplayable: set[str] = set()
    results = sp.playlist_items(
        playlist_id,
        market="from_token",
        fields="items(item(uri,is_playable,linked_from(uri)),track(uri,is_playable,linked_from(uri))),next",
        limit=100,
    )
    while results:
        for entry in results.get("items") or []:
            uri, track = _entry_uri(entry)
            if uri:
                (unplayable if track.get("is_playable") is False else playable).add(uri)
        results = sp.next(results) if results.get("next") else None
    bad = unplayable | {uri for uri in current if uri not in playable and not uri.startswith("spotify:local:")}
    if len(current) >= 10 and len(bad) * 2 > len(current):
        logger.warning("%d of %d songs in up next look unavailable; ignoring that", len(bad), len(current))
        return set(), set()
    return bad, playable - bad


def _check_playable(sp: Spotify, uris: list[str]) -> tuple[set[str], set[str]]:
    """(unplayable, playable) among uris, asking Spotify about your market.
    A song it says nothing about is in neither."""
    bad: set[str] = set()
    good: set[str] = set()
    ids = {uri.split(":")[-1]: uri for uri in uris if not uri.startswith("spotify:local:")}
    keys = list(ids)
    for start in range(0, len(keys), 50):
        for track in sp.tracks(keys[start : start + 50], market="from_token").get("tracks") or []:
            if not track or track.get("is_playable") is None:
                continue
            uri = ids.get((track.get("linked_from") or {}).get("id") or track.get("id"))
            if uri:
                (good if track["is_playable"] else bad).add(uri)
    return bad, good


# How many skipped songs are checked for availability in one update.
CHECK_LIMIT = 200


def _record_availability(sp: Spotify, run: dict, current: list[str]) -> dict:
    """Notes which songs can't be played in your market - those in the
    playlist, and skipped ones not looked at yet (a song that can't play is
    gone past, not skipped) - and lets back any that can be again."""
    bad, good = _unavailable_in_playlist(sp, run["playlist_id"], current)
    known_bad = set(run.get("unavailable", []))
    checked = set(run.get("checked", []))
    songs = run["songs"]
    to_check = [
        songs[i]["uri"] for i in progress(run)["skipped"] if songs[i]["uri"] not in checked
    ][:CHECK_LIMIT] + sorted(known_bad - bad)[:100]
    try:
        more_bad, more_good = _check_playable(sp, to_check) if to_check else (set(), set())
    except Exception:  # not worth failing the update for
        logger.warning("couldn't check which songs are unavailable", exc_info=True)
        to_check, more_bad, more_good = [], set(), set()

    def change(saved: dict) -> None:
        now_bad = (set(saved.get("unavailable", [])) | bad | more_bad) - good - more_good
        saved["unavailable"] = sorted(now_bad)
        saved["checked"] = sorted((set(saved.get("checked", [])) | set(to_check)) - now_bad)

    return _change(change) or run


def _missing_runs(wanted: list[str], present: set[str]) -> list[tuple[int, list[str]]]:
    """The stretches of wanted not in present, as (position, uris)."""
    runs: list[tuple[int, list[str]]] = []
    for position, uri in enumerate(wanted):
        if uri in present:
            continue
        if runs and runs[-1][0] + len(runs[-1][1]) == position:
            runs[-1][1].append(uri)
        else:
            runs.append((position, [uri]))
    return runs


# More separate insertions than this and the playlist is replaced instead.
MAX_INSERT_RUNS = 20


def write_up_next(
    sp: Spotify,
    playlist_id: str,
    wanted: list[str],
    cancel_check: CancelCheck | None = None,
    current: list[str] | None = None,
) -> str:
    """Makes the playlist hold wanted, in order, changing as little as it can:
    when the songs it should keep are already in the right order, heard and
    skipped songs are taken out and the rest put in where they go (new ones
    at the end, put-back ones at the front), so the song playing isn't
    disturbed. Otherwise the playlist is replaced. Returns what it did."""
    if current is None:
        current = _playlist_uris(sp, playlist_id)
    if current == wanted:
        return "unchanged"
    wanted_set = set(wanted)
    kept = [uri for uri in current if uri in wanted_set]
    kept_set = set(kept)
    runs = _missing_runs(wanted, kept_set)
    if (
        len(set(current)) == len(current)
        and kept == [uri for uri in wanted if uri in kept_set]
        and len(runs) <= MAX_INSERT_RUNS
    ):
        remove = [uri for uri in current if uri not in wanted_set]
        for start in range(0, len(remove), BATCH_SIZE):
            check_cancelled(cancel_check)
            sp.playlist_remove_all_occurrences_of_items(playlist_id, remove[start : start + BATCH_SIZE])
        # In position order, so each run's position already counts the
        # songs put in before it.
        for position, uris in runs:
            for start in range(0, len(uris), BATCH_SIZE):
                check_cancelled(cancel_check)
                sp.playlist_add_items(playlist_id, uris[start : start + BATCH_SIZE], position=position + start)
        return f"took out {len(remove)}, put in {sum(len(u) for _, u in runs)}"
    sp.playlist_replace_items(playlist_id, wanted[:BATCH_SIZE])
    for start in range(BATCH_SIZE, len(wanted), BATCH_SIZE):
        check_cancelled(cancel_check)
        sp.playlist_add_items(playlist_id, wanted[start : start + BATCH_SIZE])
    return f"replaced with {len(wanted)}"


def is_updating() -> bool:
    return _update_lock.locked()


def _playlist_name(sp: Spotify, playlist_id: str) -> str | None:
    """The up next playlist's name as it is now on Spotify, so renaming it
    there shows on the progress page - or None if it can't be read (the
    saved name is kept)."""
    try:
        return (sp.playlist(playlist_id, fields="name") or {}).get("name") or None
    except Exception:
        logger.warning("couldn't read the up next playlist's name", exc_info=True)
        return None


def update(sp: Spotify, sync: bool = True, cancel_check: CancelCheck | None = None) -> dict | None:
    """Syncs the scrobbles, then brings the up next playlist up to date:
    heard and skipped songs out, topped back up to UP_NEXT_SIZE. Returns the
    progress, or None when there's no listen-through or an update is already
    running."""
    if not _update_lock.acquire(blocking=False):
        return None
    try:
        run = load()
        if run is None:
            return None
        error = None
        try:
            if sync:
                scrobble_history.sync(cancel_check)
            current = songs_module.retry_network(lambda: _playlist_uris(sp, run["playlist_id"]))
            run = songs_module.retry_network(lambda: _record_availability(sp, run, current))
            state = progress(run)
            wanted = [run["songs"][i]["uri"] for i in state["up_next"]]
            outcome = songs_module.retry_network(
                lambda: write_up_next(sp, run["playlist_id"], wanted, cancel_check, current)
            )
            logger.info("up next: %s", outcome)
        except Exception as exc:  # shown on the page; the next update tries again
            logger.exception("listen-through update failed")
            error = str(exc) or exc.__class__.__name__
            state = None
        name = _playlist_name(sp, run["playlist_id"])

        def change(saved: dict) -> None:
            saved["updated_at"] = int(time.time())
            saved["update_error"] = error
            if name:
                saved["playlist_name"] = name

        _change(change)
        return state
    finally:
        _update_lock.release()


def update_in_background(get_client, min_age_seconds: int = 120) -> bool:
    """Starts an update on its own thread unless one ran in the last
    min_age_seconds or one is running. Returns whether it started one."""
    global _last_attempt
    run = load()
    if run is None or is_updating():
        return False
    latest = max(run.get("updated_at") or 0, _last_attempt)
    if time.time() - latest < min_age_seconds:
        return False
    _last_attempt = time.time()

    def work() -> None:
        sp = get_client()
        if sp is not None:
            update(sp)

    threading.Thread(target=work, daemon=True).start()
    return True


def when(seconds: int | None) -> str:
    if not seconds:
        return ""
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
