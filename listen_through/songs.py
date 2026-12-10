from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone

import requests
from spotipy import Spotify

from core.cancellation import CancelCheck, check_cancelled
from core.paths import DATA_DIR
import lastfm.scrobble_history as scrobble_history
import playlists.duplicates as duplicates_module
import playlists.playlist_cache as playlist_cache_module

logger = logging.getLogger(__name__)

# Listen Through's song list: every song in the source playlists (and Liked
# Songs), minus the songs of filtered artists that weren't ticked, with the
# same song on different releases collapsed to one.
#
# Reading the playlists is the slow part, so it's done once, by build_pool,
# and saved. Everything after that (ticking songs, filtering artists,
# removing duplicates) is worked out from the saved pool in memory, so
# changing a tick shows its effect at once.
POOL_PATH = DATA_DIR / "listen_through_pool.json"

LIKED_SONGS_ID = "liked_songs"

# Only what the song list needs from each track, to keep the saved pool small.
_KEPT_FIELDS = (
    "uri",
    "name",
    "artists",
    "artist_names",
    "album",
    "album_id",
    "album_type",
    "album_total_tracks",
    "disc_number",
    "track_number",
    "is_local",
    "duration_ms",
    "release_date",
)

# When the same song is on several releases, the one on an album is kept
# over a single's, and either over a compilation's.
_ALBUM_TYPE_RANK = {"album": 0, "single": 1, "compilation": 2}


# --- Song identity -----------------------------------------------------------


def song_key(track: dict) -> str:
    """Identifies a song across its releases: its first artist and its title
    with version labels (remaster, "feat." credits...) dropped. Ticks are
    saved against it, so ticking a song covers every release of it.

    The first artist is the "artists" text up to the first ", ". For a name
    with a comma in it ("Tyler, The Creator") that cuts the name short, but
    it's only ever used to make the key, never to tell artists apart - and
    keys made this way are what picks made earlier were saved under, so
    they can be imported."""
    first_artist = (track.get("artists") or "").split(", ")[0].lower()
    title = duplicates_module._release_title(track["name"])
    return hashlib.sha1(f"{first_artist}\0{title}".encode()).hexdigest()[:10]


# --- Last.fm plays -----------------------------------------------------------


def plays_index() -> dict[tuple[str, str], int]:
    index: dict[tuple[str, str], int] = {}
    for artist, name, count in scrobble_history.track_plays():
        key = (artist.strip().casefold(), name.strip().casefold())
        index[key] = index.get(key, 0) + count
    return index


def plays_for(track: dict, index: dict[tuple[str, str], int]) -> int:
    """All-time Last.fm scrobbles of the track's artist and title. Last.fm
    lists one artist, normally the first; the artists are tried as the first
    one, then the first two joined with ", ", and so on, which also finds a
    name with a comma in it. The artists come from the list Spotify gave,
    never by splitting the joined text."""
    name = (track.get("name") or "").strip().casefold()
    artists = track.get("artist_names") or [track.get("artists") or ""]
    for end in range(1, len(artists) + 1):
        plays = index.get((", ".join(artists[:end]).strip().casefold(), name))
        if plays:
            return plays
    return 0


# --- Building the pool --------------------------------------------------------


def retry_network(call, attempts: int = 3):
    """Runs call(), trying again after a timeout or dropped connection (a long
    run of lookups meets a few); raises the last error if every attempt
    fails. Spotify errors, like a rate limit, are left to the caller."""
    for attempt in range(1, attempts + 1):
        try:
            return call()
        except requests.exceptions.RequestException:
            if attempt == attempts:
                raise
            logger.warning("network error talking to Spotify, trying again", exc_info=True)
            time.sleep(2 * attempt)


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compact(track: dict) -> dict:
    return {field: track.get(field) for field in _KEPT_FIELDS}


def build_pool(sp: Spotify, state: dict, cancel_check: CancelCheck | None = None) -> dict:
    """Reads every source playlist (and Liked Songs, if chosen), merges the
    songs by Spotify URI, attaches Last.fm play counts and saves the result
    as the pool. Reading is all it does to Spotify. Returns {"tracks",
    "sources", "missing"} counts for the page to report."""
    listing: dict[str, dict] = {}
    results = sp.current_user_playlists(limit=50)
    while results:
        for playlist in results["items"]:
            listing[playlist["id"]] = playlist
        check_cancelled(cancel_check)
        results = sp.next(results) if results.get("next") else None

    wanted = [pid for pid in state["playlist_ids"] if pid in listing]
    missing = len(state["playlist_ids"]) - len(wanted)
    if missing:
        logger.info("%d chosen playlist(s) are no longer in your library, skipping them", missing)
    known = {pid: playlist_cache_module.listing_info(listing[pid]) for pid in wanted}
    fetched = playlist_cache_module.get_playlists(sp, wanted, cancel_check, known)

    sources: list[dict] = []
    by_uri: dict[str, dict] = {}

    def add_source(source_id: str, name: str, tracks: list[dict]) -> None:
        index = len(sources)
        sources.append({"id": source_id, "name": name, "count": len(tracks)})
        for track in tracks:
            entry = by_uri.get(track["uri"])
            if entry is None:
                entry = by_uri[track["uri"]] = {**compact(track), "sources": []}
            if index not in entry["sources"]:
                entry["sources"].append(index)

    if state["liked"]:
        add_source(
            LIKED_SONGS_ID, "Liked Songs", playlist_cache_module.get_liked_songs_tracks(sp, cancel_check)
        )
    for pid in wanted:
        add_source(pid, fetched[pid]["name"], fetched[pid]["tracks"])
    check_cancelled(cancel_check)

    logger.info("syncing your scrobbles to count plays")
    scrobble_history.sync(cancel_check)
    index = plays_index()
    tracks = list(by_uri.values())
    for track in tracks:
        track["plays"] = plays_for(track, index)

    pool = {
        "built_at": now(),
        "sources": sources,
        "tracks": tracks,
    }
    temp = POOL_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(pool))
    os.replace(temp, POOL_PATH)
    logger.info(
        "song pool built: %d unique songs from %d sources (%d entries)",
        len(tracks),
        len(sources),
        sum(s["count"] for s in sources),
    )
    return {"tracks": len(tracks), "sources": len(sources), "missing": missing}


_pool_lock = threading.Lock()
_pool_cache: tuple[int, dict] | None = None


def load_pool() -> dict | None:
    """The saved pool, or None if it hasn't been built. Kept in memory until
    the file changes."""
    global _pool_cache
    try:
        stamp = POOL_PATH.stat().st_mtime_ns
    except OSError:
        return None
    with _pool_lock:
        if _pool_cache is None or _pool_cache[0] != stamp:
            try:
                _pool_cache = (stamp, json.loads(POOL_PATH.read_text()))
            except (json.JSONDecodeError, OSError):
                logger.warning("song pool file unreadable", exc_info=True)
                return None
        return _pool_cache[1]


# --- The song list ------------------------------------------------------------


def _preference(track: dict) -> tuple:
    """Sorts the releases of one song best first: an album's before a
    single's before a compilation's, then the earliest release (so the
    original rather than a deluxe or anniversary edition)."""
    return (
        _ALBUM_TYPE_RANK.get(track.get("album_type"), 3),
        track.get("release_date") or "9999",
        track["uri"],
    )


def _artist_set(track: dict) -> set[str]:
    return {name.casefold() for name in track.get("artist_names") or []}


_view_lock = threading.Lock()
_view_cache: dict[tuple, dict] = {}


def view(
    pool: dict,
    state: dict,
    swapped: dict[str, dict] | None = None,
    extras: list[dict] | None = None,
    inputs_version: tuple = (),
) -> dict:
    """The song list worked out from the pool and the saved choices:
    {"songs": [...], "held_back": [...], "local": [...], "duplicates":
    [{"kept", "dropped": [...]}], "counts": {...}}. Kept until the pool or
    the choices change.

    swapped maps a local file's URI to the Spotify track approved to replace
    it, which then goes through the artist filter and duplicate removal like
    any other song; a local file with no swap is left out. extras are songs
    added to the list on purpose (the missing half of a joined pair), kept
    whatever the artist filter says, and kept over the same song from
    another release. inputs_version stands for whatever
    swapped and extras were made from, so the result is rebuilt when it
    changes."""
    swapped = swapped or {}
    extras = extras or []
    signature = (
        pool["built_at"],
        json.dumps([state["artists"], sorted(state["picks"].items())]),
        inputs_version,
    )
    with _view_lock:
        if signature in _view_cache:
            return _view_cache[signature]

    picks = state["picks"]
    filtered = {name.casefold() for name in state["artists"]}
    pool_uris = {t["uri"] for t in pool["tracks"]}
    kept: list[dict] = []
    held_back: list[dict] = []
    local: list[dict] = []
    swapped_in = 0
    swapped_already_there = 0
    for track in pool["tracks"]:
        if track["is_local"]:
            replacement = swapped.get(track["uri"])
            if replacement is None:
                local.append(track)
                continue
            swapped_in += 1
            if replacement["uri"] in pool_uris:
                swapped_already_there += 1
                continue  # already in the pool as itself
            track = replacement
        if filtered & _artist_set(track) and not picks.get(song_key(track)):
            held_back.append(track)
        else:
            kept.append(track)

    # Extras join in the duplicate check and win it (the latest one, if two
    # are the same song), so a song added by hand from one release replaces
    # the same song from another.
    extra_order = {t["uri"]: i for i, t in enumerate(extras)}
    kept_uris = {t["uri"] for t in kept}
    added = [t for t in extras if t["uri"] not in kept_uris]
    kept.extend(added)

    duplicates = []
    dropped: set[str] = set()
    for cluster in duplicates_module._release_clusters(kept):
        best, *others = sorted(
            cluster,
            key=lambda t: (t["uri"] not in extra_order, -extra_order.get(t["uri"], 0), _preference(t)),
        )
        duplicates.append({"kept": best, "dropped": others})
        dropped.update(t["uri"] for t in others)
    songs = [t for t in kept if t["uri"] not in dropped]

    result = {
        "songs": songs,
        "held_back": held_back,
        "local": local,
        "duplicates": duplicates,
        "counts": {
            "entries": sum(s["count"] for s in pool["sources"]),
            "unique": len(pool["tracks"]),
            "held_back": len(held_back),
            "local": len(local),
            "swapped": swapped_in,
            "duplicates": len(dropped) + swapped_already_there,
            "extras": len(added),
            "songs": len(songs),
        },
    }
    with _view_lock:
        # A few are kept: building the list takes two passes (see
        # listing.current), and the first must not push out the second.
        while len(_view_cache) >= 4:
            _view_cache.pop(next(iter(_view_cache)))
        _view_cache[signature] = result
    return result


# --- Filtered artists ---------------------------------------------------------


def artist_counts(pool: dict) -> dict[str, tuple[str, int]]:
    """Every artist in the pool, as {lowercased name: (name, songs)} - for
    finding the artist a typed name means."""
    counts: dict[str, list] = {}
    for track in pool["tracks"]:
        for name in track.get("artist_names") or []:
            entry = counts.setdefault(name.casefold(), [name, 0])
            entry[1] += 1
    return {key: (name, songs) for key, (name, songs) in counts.items()}


def find_artist(pool: dict, typed: str) -> str | None:
    """The artist's name as it's spelt in the pool, for a typed name that
    matches one ignoring case."""
    found = artist_counts(pool).get(typed.strip().casefold())
    return found[0] if found else None


def suggest_artists(pool: dict, typed: str, limit: int = 8) -> list[dict]:
    """Artists whose name contains what's been typed, the ones with the most
    songs first."""
    needle = typed.strip().casefold()
    if not needle:
        return []
    matches = [(songs, name) for key, (name, songs) in artist_counts(pool).items() if needle in key]
    matches.sort(key=lambda m: (-m[0], m[1].casefold()))
    return [{"name": name, "songs": songs} for songs, name in matches[:limit]]


def artist_review(pool: dict, state: dict) -> list[dict]:
    """For each filtered artist, their songs and features in the pool - one
    row per song however many releases it's on - with whether each is ticked:
    [{"name", "ticked", "total", "rows": [{"key", "name", "artists",
    "albums", "plays", "ticked", "main"}]}]. Most played songs first."""
    picks = state["picks"]
    reviews = []
    for artist in state["artists"]:
        wanted = artist.casefold()
        rows: dict[str, dict] = {}
        for track in pool["tracks"]:
            names = [n.casefold() for n in track.get("artist_names") or []]
            if wanted not in names:
                continue
            key = song_key(track)
            row = rows.get(key)
            if row is None:
                row = rows[key] = {
                    "key": key,
                    "name": track["name"],
                    "artists": track["artists"],
                    "albums": [],
                    "plays": 0,
                    "ticked": bool(picks.get(key)),
                    "main": names[0] == wanted,
                }
            if len(track["name"]) < len(row["name"]):
                row["name"] = track["name"]
            if track["album"] and track["album"] not in row["albums"]:
                row["albums"].append(track["album"])
            # The same plays count is found for every release with the same
            # title, so it's the most of them, not the sum.
            row["plays"] = max(row["plays"], track.get("plays") or 0)
            row["main"] = row["main"] or names[0] == wanted
        ordered = sorted(rows.values(), key=lambda r: (-r["plays"], r["name"].casefold()))
        reviews.append(
            {
                "name": artist,
                "rows": ordered,
                "total": len(ordered),
                "ticked": sum(1 for r in ordered if r["ticked"]),
            }
        )
    return reviews


# --- Importing picks made elsewhere ---------------------------------------------


def parse_picks(text: str) -> dict[str, bool]:
    """Ticks from JSON text: an object of song key -> true/false, either on
    its own or under a "picks" or "v" key (the way the page the first picks
    were made on saved them). Raises ValueError if it isn't one."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("That isn't valid JSON.") from exc
    if isinstance(data, dict):
        for wrapper in ("picks", "v"):
            if isinstance(data.get(wrapper), dict):
                data = data[wrapper]
                break
    if not isinstance(data, dict):
        raise ValueError("Expected an object of song keys and true/false.")
    picks = {key: value for key, value in data.items() if isinstance(value, bool)}
    if not picks:
        raise ValueError("No song keys with true/false values found.")
    return picks
