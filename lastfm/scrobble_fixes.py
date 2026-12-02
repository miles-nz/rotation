from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from urllib.parse import quote_plus

from spotipy import Spotify

from core.cancellation import CancelCheck, OperationCancelled, check_cancelled
from core.paths import DATA_DIR
import lastfm.find_more_like_this as find_more
import lastfm.most_played as most_played
import lastfm.resolve_cache as resolve_cache
import lastfm.scrobble_history as scrobble_history
import spotify.rate_limit as spotify_rate_limit
from playlists.playlist_swap import _release_day, _years_apart_more_than, normalized_signature

logger = logging.getLogger(__name__)

# Scrobble Fixes: Last.fm's API can't edit a scrobble, but its website can
# re-file every scrobble of a track under another album in one go. This
# keeps the list of songs whose scrobbles are filed under a single or EP
# even though they're on a full album, so the edits can be made later (at a
# computer, say) and ticked off here. On disk, so it survives redeploys and
# is the same from every device.
FIXES_PATH = DATA_DIR / "scrobble_fixes.json"

TO_FIX = "to_fix"
FIXED = "fixed"
DISMISSED = "dismissed"

# A song's single only maps to an album once more than this share of that
# album's songs have been played at least once, under any release. The
# single version counts towards its own song, so the album cut needn't have
# been played first.
COVERAGE_THRESHOLD = 0.75

# Seconds between Spotify calls. A first scan makes thousands of them (several
# per artist) and bursting through them got the app locked out of Spotify for
# about a day, so they're spaced out: roughly 100 a minute.
SPOTIFY_CALL_INTERVAL = 0.6

# Spotify files EPs under "single" too, so a release can have several songs;
# one that's had more songs than this scrobbled from it is an album that
# happens to be called like a single, not worth looking up.
MAX_RELEASE_SONGS = 8

# The artist needs at least this many different songs played for any album
# of theirs to be more than 75% played.
MIN_ARTIST_SONGS = 3

# An album released this many years after the single is a later reissue or
# compilation, not the album the single came from (same rule as Album Swap).
MAX_YEARS_ALBUM_AFTER_SINGLE = 4

# Albums that are a different recording of the songs, not the album a
# single came from (editions and reissues are excluded separately, by the
# same pattern Find More Like This uses).
_OTHER_RECORDING_RE = re.compile(
    r"\blive\b.*\b(?:at|in|from)\b|[\(\[-]\s*live\b|\bunplugged\b|\bsessions?\b|\bremixes\b|"
    r"\bremixed\b|\binstrumentals?\b|\bgreatest hits\b|\bbest of\b|\bkaraoke\b|\btribute\b|\bcovers?\b",
    re.IGNORECASE,
)
_SINGLE_OR_EP_SUFFIX_RE = re.compile(r"\s*[-(]\s*(?:single|ep)\)?\s*$", re.IGNORECASE)

_lock = threading.Lock()


# --- Storage ----------------------------------------------------------------


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read() -> dict[str, dict]:
    if not FIXES_PATH.exists():
        return {}
    try:
        return json.loads(FIXES_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("scrobble fixes file unreadable, starting fresh", exc_info=True)
        return {}


def _write(items: dict[str, dict]) -> None:
    temp = FIXES_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(items))
    os.replace(temp, FIXES_PATH)


def item_key(artist: str, track: str) -> str:
    return resolve_cache.track_key(artist, track)


def _make_item(
    artist: str,
    name: str,
    from_albums: list[str],
    to_album: dict,
    to_track: str,
    span: tuple[int, int],
    source: str,
) -> dict:
    return {
        "key": item_key(artist, name),
        "artist": artist,
        "name": name,
        "from_albums": from_albums,
        "to_album": to_album,
        "to_track": to_track,
        "span": [span[0], span[1]],
        "state": TO_FIX,
        "source": source,
        "added": _now(),
        "updated": _now(),
    }


def add_items(items: list[dict]) -> int:
    """Adds songs to the list unless they're already on it in any state
    (to fix, fixed or dismissed). Returns how many were new."""
    if not items:
        return 0
    with _lock:
        stored = _read()
        added = 0
        for item in items:
            if item["key"] not in stored:
                stored[item["key"]] = item
                added += 1
        if added:
            _write(stored)
    return added


def get(key: str) -> dict | None:
    with _lock:
        return _read().get(key)


def _set_state(key: str, state: str) -> bool:
    with _lock:
        stored = _read()
        item = stored.get(key)
        if item is None:
            return False
        item["state"] = state
        item["updated"] = _now()
        _write(stored)
    return True


def dismiss(key: str) -> bool:
    return _set_state(key, DISMISSED)


def restore(key: str) -> bool:
    """Puts a dismissed (or fixed) song back on the to-fix list."""
    return _set_state(key, TO_FIX)


def pending_count() -> int:
    with _lock:
        return sum(1 for item in _read().values() if item["state"] == TO_FIX)


def mark_fixed(key: str) -> int | None:
    """Records that the song's scrobbles were edited on Last.fm: moves them
    to the target album in the local history, so the other Last.fm tools see
    the edit straight away, and takes the song off the to-fix list. Returns
    how many local scrobbles moved, or None if the song isn't on the list."""
    item = get(key)
    if item is None:
        return None
    moved = scrobble_history.move_to_album(
        item["artist"],
        item["name"],
        item["from_albums"],
        item["to_album"]["name"],
        item["to_album"].get("image_url"),
    )
    _set_state(key, FIXED)
    logger.info("scrobble fixes: marked '%s - %s' fixed (%d scrobble(s) moved)", item["artist"], item["name"], moved)
    return moved


def lastfm_track_url(artist: str, track: str) -> str | None:
    """The track's page in the user's Last.fm library, where scrobbles can
    be edited."""
    username = os.environ.get("LASTFM_USERNAME")
    if not username:
        return None
    return (
        f"https://www.last.fm/user/{quote_plus(username)}/library/music/"
        f"{quote_plus(artist)}/_/{quote_plus(track)}"
    )


def _enrich(item: dict, by_album: dict[str, int]) -> dict:
    single_plays = [{"album": a, "plays": by_album[a]} for a in item["from_albums"] if a in by_album]
    return {
        **item,
        "single_plays": single_plays,
        "total_single_plays": sum(p["plays"] for p in single_plays),
        "album_plays": by_album.get(item["to_album"]["name"], 0),
        "lastfm_url": lastfm_track_url(item["artist"], item["name"]),
    }


def counts() -> dict[str, int]:
    """How many songs are in each state."""
    with _lock:
        stored = list(_read().values())
    return {state: sum(1 for i in stored if i["state"] == state) for state in (TO_FIX, FIXED, DISMISSED)}


def view_item(key: str) -> dict | None:
    """One song as view() shows it, without reading the whole history."""
    item = get(key)
    if item is None:
        return None
    by_album = {
        row["album"]: row["plays"] for row in scrobble_history.release_plays(item["artist"], item["name"])
    }
    return _enrich(item, by_album)


def _sort_to_fix(items: list[dict]) -> list[dict]:
    """Artists ordered by their most-played song, each artist's songs kept
    together right after it, grouped by the album they should be on (A-Z) and
    most played first within an album. The page's script applies the same
    order when a song moves back onto the list."""
    top: dict[str, int] = {}
    for item in items:
        artist = item["artist"].lower()
        top[artist] = max(top.get(artist, 0), item["total_single_plays"])
    return sorted(
        items,
        key=lambda i: (
            -top[i["artist"].lower()],
            i["artist"].lower(),
            i["to_album"]["name"].lower(),
            -i["total_single_plays"],
            i["name"].lower(),
        ),
    )


def view() -> dict[str, list[dict]]:
    """The list as {"to_fix": [...], "fixed": [...], "dismissed": [...]}, each
    song with its live scrobble counts from the local history:
    "single_plays" ({"album", "plays"} per release it's still filed under),
    "total_single_plays" and "album_plays" (under the target album)."""
    with _lock:
        stored = list(_read().values())
    plays: dict[tuple[str, str], dict[str, int]] = {}
    if stored:
        for row in scrobble_history.release_plays():
            plays.setdefault((row["artist"], row["name"]), {})[row["album"]] = row["plays"]

    grouped: dict[str, list[dict]] = {TO_FIX: [], FIXED: [], DISMISSED: []}
    for item in stored:
        grouped[item["state"]].append(_enrich(item, plays.get((item["artist"], item["name"]), {})))
    grouped[TO_FIX] = _sort_to_fix(grouped[TO_FIX])
    grouped[FIXED].sort(key=lambda i: i["updated"], reverse=True)
    grouped[DISMISSED].sort(key=lambda i: (i["artist"].lower(), i["name"].lower()))
    return grouped


# --- Matching ---------------------------------------------------------------


def _song_key(title: str) -> str:
    """Same-song key for a title: Album Swap's "same song" rule (a trailing
    single-release suffix is dropped), then loosened over accents and
    punctuation so Last.fm's and Spotify's spellings line up. Version tags
    like "- Remix" are kept, so a remix single doesn't match the album cut."""
    return most_played._normalize_name(normalized_signature("", title)[1])


def _release_key(name: str) -> str:
    return most_played._normalize_name(_SINGLE_OR_EP_SUFFIX_RE.sub("", name))


def _artist_key(name: str) -> str:
    return name.strip().lower()


def _best_album(song: str, single: dict, albums: list[dict]) -> tuple[dict, str] | None:
    """The album a song from `single` should be filed under: of the
    full-album releases that have it and enough of their songs played, the
    earliest released (so a later edition doesn't win). Returns
    (album release, the song's name on the album), or None."""
    single_day = _release_day(single.get("release_date"))
    best: tuple[tuple, dict, str] | None = None
    for album in albums:
        track_name = album["songs"].get(song)
        if track_name is None or album["coverage"] <= COVERAGE_THRESHOLD:
            continue
        album_day = _release_day(album["release_date"])
        if single_day and album_day and _years_apart_more_than(single_day, album_day, MAX_YEARS_ALBUM_AFTER_SINGLE):
            continue
        order = (album["release_date"] or "9999", album["total_tracks"], album["id"])
        if best is None or order < best[0]:
            best = (order, album, track_name)
    return (best[1], best[2]) if best else None


def _to_album(album: dict) -> dict:
    return {
        "id": album["id"],
        "name": album["name"],
        "image_url": album.get("image_url"),
        "release_date": album.get("release_date"),
    }


def _album_candidates(
    sp: Spotify,
    caches: find_more._Caches,
    releases: list[dict],
    played: set[str],
    cancel_check: CancelCheck | None,
) -> list[dict]:
    """The artist's full albums (leaving out live, remix and compilation-style
    releases and deluxe/anniversary editions, whose songs the standard
    edition has), each with its songs by same-song key and what share of
    them have been played."""
    candidates = []
    for release in releases:
        if release["album_type"] != "album":
            continue
        if _OTHER_RECORDING_RE.search(release["name"]) or find_more._REISSUE_RELEASE_RE.search(release["name"]):
            continue
        check_cancelled(cancel_check)
        tracks = find_more._album_tracks(sp, caches, release["id"])
        songs = {_song_key(t["name"]): t["name"] for t in tracks}
        if not songs:
            continue
        candidates.append(
            {
                **release,
                "songs": songs,
                "coverage": len(played & set(songs)) / len(songs),
            }
        )
    return candidates


class _NotCached(Exception):
    """A Spotify lookup the cache-only scan doesn't have saved."""


class _CacheOnlySpotify:
    """Stands in for a Spotify client in a cache-only scan: any call means
    the answer isn't saved, so that artist is skipped."""

    def __getattr__(self, name: str):
        def call(*args, **kwargs):
            raise _NotCached(name)

        return call


def _find_fixes(
    sp: Spotify,
    rows: list[dict],
    cancel_check: CancelCheck | None,
    stats: dict,
    cache_only: bool = False,
) -> None:
    """Songs scrobbled from a single/EP release that are on a full album of
    the artist's that's been mostly played, added to the list as they're
    found (so a scan that stops partway keeps what it found). `rows` is
    scrobble_history.release_plays(). Fills stats with found / added /
    skipped (artists with no saved Spotify lookup, in a cache-only scan)."""
    played: dict[str, set[str]] = {}
    artists: dict[str, dict] = {}
    for row in rows:
        played.setdefault(_artist_key(row["artist"]), set()).add(_song_key(row["name"]))
        entry = artists.setdefault(row["artist"], {"plays": 0, "releases": {}})
        entry["plays"] += row["plays"]
        if row["album"]:
            entry["releases"].setdefault(row["album"], []).append(row)

    # Artists that can't have a fixable song are skipped before any Spotify
    # lookup: too few songs played for a mostly-played album, or nothing
    # that could be a single.
    candidates = [
        (name, entry)
        for name, entry in artists.items()
        if len(played[_artist_key(name)]) >= MIN_ARTIST_SONGS
        and any(len(r) <= MAX_RELEASE_SONGS for r in entry["releases"].values())
    ]
    candidates.sort(key=lambda c: -c[1]["plays"])
    logger.info("scrobble fixes: checking %d artist(s) with a possible single on Spotify", len(candidates))

    caches = find_more._Caches()
    found: dict[tuple[str, str], dict] = {}
    saved: set[tuple[str, str]] = set()
    stats.update(found=0, added=0, skipped=0)

    def flush() -> None:
        new = [item for key, item in found.items() if key not in saved]
        saved.update(found)
        stats["added"] += add_items(new)
        stats["found"] = len(found)

    try:
        for index, (artist, entry) in enumerate(candidates, 1):
            check_cancelled(cancel_check)
            before = set(found)
            try:
                _check_artist(sp, caches, artist, entry["releases"], played[_artist_key(artist)], found, cancel_check)
            except BaseException as exc:
                # An artist is all-or-nothing: drop what a failed check half-found.
                for key in set(found) - before:
                    del found[key]
                if isinstance(exc, _NotCached):
                    stats["skipped"] += 1
                elif isinstance(exc, Exception) and not isinstance(exc, (OperationCancelled, spotify_rate_limit.RateLimitedTooLong)):
                    logger.warning("scrobble fixes: checking %r failed, skipping them", artist, exc_info=True)
                else:
                    raise
            if index % 25 == 0:
                logger.info("scrobble fixes: checked %d of %d artists, %d song(s) found so far", index, len(candidates), len(found))
                if not cache_only:
                    _save_caches(caches)
                flush()
    finally:
        if not cache_only:
            _save_caches(caches)
        flush()


def _save_caches(caches: find_more._Caches) -> None:
    for name in ("find_more_spotify_artists", "artist_releases", "album_tracks"):
        resolve_cache.save(name, caches.data[name])


def _check_artist(
    sp: Spotify,
    caches: find_more._Caches,
    artist: str,
    scrobbled_releases: dict[str, list[dict]],
    played: set[str],
    found: dict[tuple[str, str], dict],
    cancel_check: CancelCheck | None,
) -> None:
    spotify_artist = find_more._spotify_artist(sp, caches, find_more.artist_key(artist), artist)
    if not spotify_artist.get("found"):
        return
    artist_id = spotify_artist["uri"].split(":")[-1]
    releases = caches.get(
        "artist_releases", artist_id, find_more.RELEASES_TTL_DAYS, lambda: find_more._fetch_releases(sp, artist_id)
    )
    singles = {_release_key(r["name"]): r for r in releases if r["album_type"] == "single"}
    album_names = {_release_key(r["name"]) for r in releases if r["album_type"] == "album"}

    albums: list[dict] | None = None
    for release_name, track_rows in scrobbled_releases.items():
        key = _release_key(release_name)
        single = singles.get(key)
        # A release named like one of the artist's albums is the album.
        if len(track_rows) > MAX_RELEASE_SONGS or single is None or key in album_names:
            continue
        if albums is None:
            albums = _album_candidates(sp, caches, releases, played, cancel_check)
        for row in track_rows:
            match = _best_album(_song_key(row["name"]), single, albums)
            if match is None:
                continue
            album, album_track = match
            song = found.setdefault(
                (row["artist"], row["name"]),
                _make_item(row["artist"], row["name"], [], _to_album(album), album_track, (row["first"], row["last"]), "scan"),
            )
            song["from_albums"].append(release_name)
            song["span"] = [min(song["span"][0], row["first"]), max(song["span"][1], row["last"])]


# --- Jobs -------------------------------------------------------------------


def scan(sp: Spotify | None, cancel_check: CancelCheck | None = None, cache_only: bool = False) -> dict:
    """Syncs the scrobble history, finds songs filed under a single or EP
    that are on a mostly-played full album, and adds the new ones to the
    list. With cache_only it makes no Spotify calls: it only uses lookups
    saved by earlier scans (and skips artists that have none), so it works
    while Spotify is rate-limiting the app. Returns {"found": songs matching,
    "added": the ones not already on the list, "skipped": artists with no
    saved lookup (cache-only)}."""
    if cache_only:
        sp = _CacheOnlySpotify()  # type: ignore[assignment]
    else:
        sp = spotify_rate_limit.throttled(sp, cancel_check, min_interval=SPOTIFY_CALL_INTERVAL)
    scrobble_history.sync(cancel_check)
    check_cancelled(cancel_check)
    stats: dict = {}
    _find_fixes(sp, scrobble_history.release_plays(), cancel_check, stats, cache_only)
    logger.info(
        "scrobble fixes: found %d song(s), %d new, %d artist(s) without a saved lookup",
        stats["found"], stats["added"], stats["skipped"],
    )
    return {"found": stats["found"], "added": stats["added"], "skipped": stats["skipped"]}


def verify(key: str, cancel_check: CancelCheck | None = None) -> dict:
    """Re-pulls the song's scrobbles from Last.fm (everything between its
    first and last scrobble - this can be most of your history for a song
    played for years) and checks where they're filed now: the song is fixed
    if none are left under the single, and goes back on the to-fix list if
    some are. Returns {"key", "state", "remaining", "message"}."""
    item = get(key)
    if item is None:
        return {"key": key, "state": None, "remaining": 0, "message": "That song isn't on the list any more."}
    label = f"{item['artist']} - {item['name']}"

    def under_single() -> list[dict]:
        return [
            r
            for r in scrobble_history.release_plays()
            if r["artist"] == item["artist"] and r["name"] == item["name"] and r["album"] in item["from_albums"]
        ]

    # Once marked fixed the local scrobbles no longer show where the song's
    # span was, so the stored one is the fallback.
    rows = under_single()
    span = (min(r["first"] for r in rows), max(r["last"] for r in rows)) if rows else tuple(item["span"])
    logger.info("scrobble fixes: re-reading %s from Last.fm", label)
    scrobble_history.resync_range(span[0], span[1] + 1, cancel_check)

    remaining = sum(r["plays"] for r in under_single())
    if remaining:
        _set_state(key, TO_FIX)
        message = (
            f"{label}: Last.fm still has {remaining} scrobble{'s' if remaining != 1 else ''} filed under the "
            "single, so it's back on the to-fix list."
        )
        return {"key": key, "state": TO_FIX, "remaining": remaining, "message": message}
    _set_state(key, FIXED)
    return {
        "key": key,
        "state": FIXED,
        "remaining": 0,
        "message": f"{label}: confirmed on Last.fm - nothing is filed under the single any more.",
    }


# --- Album Swap -------------------------------------------------------------


def add_from_swaps(swaps: list[dict]) -> int:
    """Adds the songs of applied Album Swap swaps whose scrobbles are filed
    under the single that was swapped out, whether or not the album's been
    mostly played - choosing the album version in a playlist is enough.
    `swaps` are playlist_swap.find_swaps() entries. Reads the local history
    only. Returns how many songs were added."""
    if not swaps:
        return 0
    index: dict[tuple[str, str], list[dict]] = {}
    for row in scrobble_history.release_plays():
        if row["album"]:
            index.setdefault((_artist_key(row["artist"]), _song_key(row["name"])), []).append(row)

    found: dict[tuple[str, str], dict] = {}
    for swap in swaps:
        from_release = swap.get("from_release") or {}
        if from_release.get("kind") == "Album":
            continue
        single = swap["single"]
        target = swap["to_release"]
        from_key = _release_key(from_release["name"]) if from_release.get("name") else None
        target_key = _release_key(target["name"])
        artist_names = {_artist_key(a) for a in single["artists"].split(",")} | {_artist_key(single["artists"])}
        to_album = {
            "id": (swap.get("edition") or {}).get("id") or swap["album_id"],
            "name": target["name"],
            "image_url": target.get("image_url"),
            "release_date": target.get("release_date"),
        }
        for artist_name in artist_names:
            for row in index.get((artist_name, _song_key(single["name"])), []):
                row_key = _release_key(row["album"])
                if row_key == target_key or (from_key is not None and row_key != from_key):
                    continue
                song = found.setdefault(
                    (row["artist"], row["name"]),
                    _make_item(
                        row["artist"], row["name"], [], to_album, swap["album_track"]["name"],
                        (row["first"], row["last"]), "swap",
                    ),
                )
                song["from_albums"].append(row["album"])
                song["span"] = [min(song["span"][0], row["first"]), max(song["span"][1], row["last"])]
    return add_items(list(found.values()))
