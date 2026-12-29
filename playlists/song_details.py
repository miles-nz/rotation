from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

from spotipy import Spotify

import core.local_year as local_year
import lastfm.scrobble_history as scrobble_history
import listen_through.run as listen_run_module
import playlists.duplicates as duplicates_module
import playlists.playlist_cache as playlist_cache_module
import playlists.playlist_filter as playlist_filter_module
import playlists.ranking_check as ranking_check_module
import playlists.snapshots as snapshots_module

logger = logging.getLogger(__name__)

# Everything the homepage says about the song that's playing: its ranking,
# its place in your yearly playlists, the other playlists it's in, its plays and
# its artist's, and where it is in a listen-through. (Its tags come from
# lastfm/song_tags.py.) All of it is read from what the app already has on disk,
# so a new song costs no Spotify calls; refresh_in_background brings the ranking playlists and scrobbles up to date
# now and then. The other playlists are as fresh as the daily snapshot (or the
# last time a tool read or changed them).
REFRESH_EVERY_SECONDS = 600

# A playlist the daily snapshot has stopped seeing was deleted or unfollowed.
# A day's grace, since one that failed to load is skipped for that day.
_GONE_AFTER = timedelta(days=2)

_refresh_lock = threading.Lock()
_last_refresh = 0.0
_add_lock = threading.Lock()

# Each playlist's songs as (uri, artists, name, duration_ms, is_local), kept
# until its saved copy changes: {playlist id: (stamp, songs)}.
_songs: dict[str, tuple[int, list[tuple]]] = {}
_progress_cache: tuple | None = None

# What plays and ranks can be counted over: the last so many days, or all time.
PLAY_PERIODS = {
    "30": "Last 30 days",
    "90": "Last 90 days",
    "180": "Last 180 days",
    "365": "Last 365 days",
    "all": "All time",
}

# (stamp, _count_plays' answer). Adding up every scrobble takes most of a
# second, so it's kept until the next sync, or until the periods have moved on.
_PERIODS_MOVE_EVERY_SECONDS = 3600
_play_counts: tuple[tuple, dict[str, tuple[Counter, Counter]]] | None = None


class ChangedSinceShown(Exception):
    """The song's ranking isn't what the page showed any more."""


# --- Matching ------------------------------------------------------------------


def _same_song(track: dict, title: str, uri, artists, name, duration_ms, is_local) -> bool:
    """Whether a playlist's song is this one: the same uri, or the same song on
    another release by Duplicate Finder's rule (artists, title without
    remaster-style labels, and nearly the same length)."""
    if uri == track["uri"]:
        return True
    if is_local or track["is_local"] or duration_ms is None or track["duration_ms"] is None:
        return False
    return (
        artists.strip().lower() == track["artists"].strip().lower()
        and abs(duration_ms - track["duration_ms"]) <= duplicates_module.RELEASE_DURATION_TOLERANCE_MS
        and duplicates_module._release_title(name) == title
    )


def _copies(track: dict, tracks: list[dict]) -> list[dict]:
    """The copies of the song among tracks, one per uri."""
    title = duplicates_module._release_title(track["name"])
    found = {
        t["uri"]: t
        for t in tracks
        if _same_song(track, title, t["uri"], t["artists"], t["name"], t.get("duration_ms"), t.get("is_local"))
    }
    return list(found.values())


def _saved_songs(playlist_id: str) -> list[tuple] | None:
    """The playlist's songs from its saved copy, or None if it has none."""
    stamp = playlist_cache_module.saved_stamp(playlist_id)
    if stamp is None:
        return None
    held = _songs.get(playlist_id)
    if held is None or held[0] != stamp:
        tracks = playlist_cache_module.saved_tracks(playlist_id)
        if tracks is None:
            return None
        held = (
            stamp,
            [(t["uri"], t["artists"], t["name"], t.get("duration_ms"), bool(t.get("is_local"))) for t in tracks],
        )
        _songs[playlist_id] = held
    return held[1]


# --- What the page shows ----------------------------------------------------------


def _ranking(track: dict, title: str, tiers: list[dict]) -> dict | None:
    if not tiers:
        return None
    current = []
    ready = True
    for tier in tiers:
        songs = _saved_songs(tier["id"])
        if songs is None:
            ready = False
        elif any(_same_song(track, title, *song) for song in songs):
            current.append(tier["id"])
    return {
        "tiers": [{"id": t["id"], "name": t["name"]} for t in tiers],
        "current": current,
        "ready": ready,
    }


def _year_ranks(track: dict, title: str, year_lists: list[dict]) -> list[dict]:
    """The song's place in each yearly playlist it's in, 1 being the top. One
    that hasn't been read yet is left out."""
    ranks = []
    for year_list in year_lists:
        songs = _saved_songs(year_list["id"]) or []
        position = next((i for i, song in enumerate(songs, start=1) if _same_song(track, title, *song)), None)
        if position is not None:
            ranks.append({"year": year_list["year"], "position": position, "total": len(songs)})
    return ranks


def _in_playlists(track: dict, title: str, leave_out: set[str]) -> list[dict] | None:
    """Your playlists the song is in, by name. None before the first daily
    snapshot, which is what lists them."""
    known = [p for p in snapshots_module.list_playlists() if p["id"] != snapshots_module.LIKED_SONGS_ID]
    if not known:
        return None
    seen = {p["id"]: datetime.strptime(p["last_seen"], "%Y-%m-%dT%H:%M:%SZ") for p in known}
    cutoff = max(seen.values()) - _GONE_AFTER
    found = []
    for playlist in known:
        if playlist["id"] in leave_out or seen[playlist["id"]] < cutoff:
            continue
        if any(_same_song(track, title, *song) for song in _saved_songs(playlist["id"]) or []):
            found.append({"id": playlist["id"], "name": playlist["name"]})
    return found


def _count_plays() -> dict[str, tuple[Counter, Counter]]:
    """Plays of every song and of every artist in each of PLAY_PERIODS, as
    {period: (songs, artists)}, keyed as listen_through.run names them."""
    global _play_counts
    stamp = (scrobble_history.synced_through(), int(time.time() // _PERIODS_MOVE_EVERY_SECONDS))
    held = _play_counts
    if held is None or held[0] != stamp:
        recent = [period for period in PLAY_PERIODS if period != "all"]
        now = int(time.time())
        counts = {period: (Counter(), Counter()) for period in ("all", *recent)}
        for artist, name, *plays in scrobble_history.track_plays_since([now - int(p) * 86400 for p in recent]):
            key = listen_run_module._key(artist, name)
            for (songs, artists), count in zip(counts.values(), plays):
                if count:
                    songs[key] += count
                    artists[key[0]] += count
        held = _play_counts = (stamp, counts)
    return held[1]


def _rank(count: int, counts: Counter) -> int | None:
    """Where count comes among counts, 1 being the most. Equal counts share a
    rank. None for something never played."""
    return 1 + sum(other > count for other in counts.values()) if count else None


def _plays(track: dict) -> dict | None:
    """{"first" (unix seconds, None if never played), "periods": {each of
    PLAY_PERIODS: {"count", "rank", "artist_count", "artist_rank"}}}, counting
    every release of the song, or None if the listening history hasn't been
    downloaded. The artist is the first one."""
    if not scrobble_history.history_complete():
        return None
    keys = set(listen_run_module._keys(track))
    artist = listen_run_module._keys(track)[0][0]
    artists = {name for name, _ in keys}
    title = next(iter(keys))[1]
    first = scrobble_history.song_plays(
        lambda name: listen_run_module._loose(name) in artists,
        lambda name: listen_run_module._key("", name)[1] == title,
    )["first"]
    periods = {}
    for period, (song_counts, artist_counts) in _count_plays().items():
        count = sum(song_counts[key] for key in keys)
        periods[period] = {
            "count": count,
            "rank": _rank(count, song_counts),
            "artist_count": artist_counts[artist],
            "artist_rank": _rank(artist_counts[artist], artist_counts),
        }
    return {"first": first, "periods": periods}


def _listen_through(track: dict, run: dict | None) -> dict | None:
    """Where the song is in the listen-through: {"status": "heard" (with "at",
    unix seconds) | "skipped" | "unavailable" | "due" | "outside"}. None when
    there isn't one."""
    global _progress_cache
    if run is None:
        return None
    songs = run["songs"]
    index = next((i for i, s in enumerate(songs) if s["uri"] == track["uri"]), None)
    if index is None:
        keys = set(listen_run_module._keys(track))
        index = next((i for i, s in enumerate(songs) if keys & set(listen_run_module._keys(s))), None)
    if index is None:
        return {"status": "outside"}
    # Working out progress reads every scrobble since the start, so it's kept
    # until the listen-through or the scrobbles change.
    stamp = (listen_run_module.RUN_PATH.stat().st_mtime_ns, scrobble_history.synced_through())
    if _progress_cache is None or _progress_cache[0] != stamp:
        _progress_cache = (stamp, listen_run_module.progress(run))
    progress = _progress_cache[1]
    heard_at = progress["heard"].get(songs[index]["uri"])
    if heard_at is not None:
        return {"status": "heard", "at": heard_at}
    if index in progress["skipped"]:
        return {"status": "skipped"}
    if index in progress["unavailable"]:
        return {"status": "unavailable"}
    return {"status": "due"}


def details(track: dict, tiers: list[dict], year_lists: list[dict]) -> dict:
    """Everything the page says about track (see playlist_cache.track_dict).
    tiers: your ranking playlists, best first ([{"id", "name"}, ...]).
    year_lists: your yearly playlists (see playlists/year_lists.py)."""
    title = duplicates_module._release_title(track["name"])
    run = listen_run_module.load()
    leave_out = {t["id"] for t in tiers}
    if run and run.get("playlist_id"):
        leave_out.add(run["playlist_id"])  # up next: the app's own queue
    return {
        "uri": track["uri"],
        "is_local": track["is_local"],
        "ranking": _ranking(track, title, tiers),
        "year_ranks": _year_ranks(track, title, year_lists),
        "playlists": _in_playlists(track, title, leave_out),
        "plays": _plays(track),
        "listen_through": _listen_through(track, run),
    }


def refresh_in_background(get_client, tiers: list[dict], year_lists: list[dict], with_scrobbles: bool) -> bool:
    """Brings the ranking playlists' saved copies and the scrobbles up to date
    in a thread, at most every REFRESH_EVERY_SECONDS. Returns whether a
    refresh is running, so the page knows to ask again shortly.

    Of the yearly playlists, only this year's and any never read before are
    included. The rest rarely change, and the daily snapshot reads them.

    Never starts the first download of the listening history - that takes
    about 20 minutes, and belongs to a tool with a progress page."""
    global _last_refresh
    if not _refresh_lock.acquire(blocking=False):
        return True
    if _last_refresh and time.monotonic() - _last_refresh < REFRESH_EVERY_SECONDS:
        _refresh_lock.release()
        return False
    _last_refresh = time.monotonic()

    def target() -> None:
        sp = None
        try:
            sp = get_client()
            if sp is not None and tiers:
                playlist_cache_module.get_playlists(sp, [t["id"] for t in tiers])
        except Exception:
            logger.warning("now playing: couldn't refresh the ranking playlists", exc_info=True)
        this_year = local_year.current_year()
        for year_list in year_lists if sp is not None else []:
            if year_list["year"] != this_year and playlist_cache_module.saved_stamp(year_list["id"]) is not None:
                continue
            try:
                playlist_cache_module.get_playlist(sp, year_list["id"])
            except Exception:
                logger.warning("now playing: couldn't read the playlist for %d", year_list["year"], exc_info=True)
        try:
            if with_scrobbles and scrobble_history.history_complete():
                scrobble_history.sync()
                _count_plays()  # so the next answer doesn't wait for it
        except Exception:
            logger.warning("now playing: couldn't sync scrobbles", exc_info=True)
        finally:
            _refresh_lock.release()

    threading.Thread(target=target, daemon=True).start()
    return True


# --- Changes ----------------------------------------------------------------------


def move_to_ranking(sp: Spotify, track: dict, tiers: list[dict], tier_id: str, shown_ids: list[str]) -> str:
    """Puts the song in one ranking playlist and takes it out of the others,
    as Ranking Check does. Returns the playlist's name.

    shown_ids is the ranking playlists the page said the song was in. They're
    read again first, and if that's no longer right nothing is changed and
    ChangedSinceShown is raised: the move you confirmed isn't the one that
    would happen."""
    target = next(i for i, t in enumerate(tiers) if t["id"] == tier_id)
    current = playlist_cache_module.get_playlists(sp, [t["id"] for t in tiers])
    copies = {i: found for i, t in enumerate(tiers) if (found := _copies(track, current[t["id"]]["tracks"]))}
    if {tiers[i]["id"] for i in copies} != set(shown_ids):
        raise ChangedSinceShown
    # The release already in a ranking playlist is the one that moves, even
    # when another release of the song is playing.
    held = [t for found in copies.values() for t in found]
    moving = next((t for t in held if t["uri"] == track["uri"]), held[0] if held else track)
    ranking_check_module.move_song(
        sp,
        {
            "name": moving["name"],
            "uri": moving["uri"],
            "is_local": moving["is_local"],
            "tier_uris": {i: [t["uri"] for t in found] for i, found in copies.items()},
            "track": moving,
        },
        tiers,
        target,
        source="Now Playing",
    )
    return current[tier_id]["name"]


def add_to_playlist(sp: Spotify, track: dict, playlist_id: str) -> tuple[bool, str]:
    """Adds the song to the end of a playlist unless it (or another release of
    it) is already there. Returns (added, the playlist's name)."""
    with _add_lock:
        playlist = playlist_cache_module.get_playlist(sp, playlist_id)
        if _copies(track, playlist["tracks"]):
            return False, playlist["name"]
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        playlist_filter_module.add_new_tracks_to_playlist(
            sp,
            playlist_id,
            [track["uri"]],
            {t["uri"] for t in playlist["tracks"]},
            track_details=[{**track, "added_at": now}],
            current_tracks=playlist["tracks"],
        )
        return True, playlist["name"]
