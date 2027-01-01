from __future__ import annotations

import json
import logging
import os
import re
import threading

import requests
from spotipy import Spotify

from core.cancellation import CancelCheck, check_cancelled
from core.paths import DATA_DIR
import listen_through.songs as songs_module
import playlists.duplicates as duplicates_module
import playlists.playlist_cache as playlist_cache_module
import spotify.rate_limit as spotify_rate_limit

logger = logging.getLogger(__name__)

# Local files can't be added to a Spotify playlist through the API, so each
# one is swapped for the Spotify version of the same song - found by search,
# proposed here, and only used once approved. A local file with no approved
# swap stays out of the song list.
#
# Per local file: {"local": {name, artists, album, duration_ms},
# "candidates": [track, ...] best first, "decision": None | "approved" |
# "skipped", "chosen": uri | None}. On disk, so it survives redeploys and is
# the same from every device.
SWAPS_PATH = DATA_DIR / "listen_through_swaps.json"

# Seconds between searches: a first run makes one per local file.
SEARCH_INTERVAL = 0.5
SEARCH_LIMIT = 10  # Spotify's maximum since February 2026
MAX_CANDIDATES = 3

# Candidates scoring below this match on neither the title nor the artist
# well enough to be worth showing.
MIN_SCORE = 50
# A candidate this close in length, with the same title and first artist, is
# a "close match" - the swaps page can tick those in one go (still an
# approval, just in bulk).
CLOSE_DURATION_MS = 3000

_lock = threading.Lock()


# --- Storage ------------------------------------------------------------------


def load() -> dict[str, dict]:
    if not SWAPS_PATH.exists():
        return {}
    try:
        return json.loads(SWAPS_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("swaps file unreadable, starting fresh", exc_info=True)
        return {}


def _write(swaps: dict[str, dict]) -> None:
    temp = SWAPS_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(swaps))
    os.replace(temp, SWAPS_PATH)


def replace(swaps: dict[str, dict]) -> None:
    """Swaps all the saved suggestions and answers for these (from another
    copy's export)."""
    with _lock:
        _write(swaps)


def stamp() -> int:
    """Changes whenever the swaps are saved - for caching what's worked out
    from them."""
    try:
        return SWAPS_PATH.stat().st_mtime_ns
    except OSError:
        return 0


def decide(decisions: dict[str, str | None]) -> int:
    """Records the user's choice for local files: {local uri: candidate uri
    (approve that swap) | "skip" (leave the file out) | None (undecided)}.
    Returns how many changed."""
    with _lock:
        swaps = load()
        changed = 0
        for local_uri, choice in decisions.items():
            entry = swaps.get(local_uri)
            if entry is None:
                continue
            if choice is None:
                new = (None, None)
            elif choice == "skip":
                new = ("skipped", None)
            elif any(c["uri"] == choice for c in entry["candidates"]):
                new = ("approved", choice)
            else:
                continue
            if (entry["decision"], entry["chosen"]) != new:
                entry["decision"], entry["chosen"] = new
                changed += 1
        if changed:
            _write(swaps)
    return changed


def approved_tracks() -> dict[str, dict]:
    """{local uri: the Spotify track approved to replace it}."""
    approved = {}
    for local_uri, entry in load().items():
        if entry["decision"] == "approved":
            track = next((c for c in entry["candidates"] if c["uri"] == entry["chosen"]), None)
            if track is not None:
                approved[local_uri] = track
    return approved


def summary(local_uris: list[str]) -> dict:
    """Where the local files in the list stand: {"files", "looked_up",
    "unmatched", "undecided", "approved", "skipped"}. Counts only files still
    in the pool."""
    saved = load()
    entries = [saved[u] for u in local_uris if u in saved]
    return {
        "files": len(local_uris),
        "looked_up": len(entries),
        "unmatched": sum(1 for e in entries if not e["candidates"]),
        "undecided": sum(1 for e in entries if e["candidates"] and e["decision"] is None),
        "approved": sum(1 for e in entries if e["decision"] == "approved"),
        "skipped": sum(1 for e in entries if e["decision"] == "skipped"),
    }


# --- Matching -----------------------------------------------------------------


def _is_close(local: dict, candidate: dict) -> bool:
    gap = abs((candidate.get("duration_ms") or 0) - (local.get("duration_ms") or 0))
    return gap <= CLOSE_DURATION_MS if local.get("duration_ms") else True


def score(local: dict, candidate: dict) -> int:
    """How well a Spotify search result matches a local file, from its title
    (ignoring remaster labels and "feat." credits), artists and length."""
    points = 0
    wanted = duplicates_module._release_title(local["name"])
    found = duplicates_module._release_title(candidate["name"])
    if wanted == found:
        points += 50
    elif wanted and found and (wanted in found or found in wanted):
        points += 20

    local_artists = (local.get("artists") or "").casefold()
    names = [n.casefold() for n in candidate.get("artist_names") or []]
    if names and names[0] in local_artists:
        points += 30
    elif any(n in local_artists for n in names):
        points += 15

    if local.get("duration_ms"):
        gap = abs((candidate.get("duration_ms") or 0) - local["duration_ms"])
        points += 20 if gap <= CLOSE_DURATION_MS else 10 if gap <= 10000 else -10

    points += {"album": 3, "single": 2}.get(candidate.get("album_type"), 0)
    return points


def is_close_match(local: dict, candidate: dict) -> bool:
    """The same title and first artist at nearly the same length."""
    wanted = duplicates_module._release_title(local["name"])
    names = [n.casefold() for n in candidate.get("artist_names") or []]
    return (
        wanted == duplicates_module._release_title(candidate["name"])
        and bool(names)
        and names[0] in (local.get("artists") or "").casefold()
        and _is_close(local, candidate)
    )


_QUOTE_RE = re.compile(r'["\\]')


_BRACKETS_RE = re.compile(r"\s*[\(\[].*?[\)\]]")


def _queries(local: dict) -> list[str]:
    """Searches to try, most specific first. A local file's artist tag can
    list several artists in one string, so only its start is used, and the
    title is searched without bracketed parts like "(feat. X)", which a
    field search won't match. The last search is the plain one, ignoring
    fields."""
    artist = _QUOTE_RE.sub(" ", re.split(r"[,;/&]| feat\.| ft\.", local.get("artists") or "")[0]).strip()
    title = _QUOTE_RE.sub(" ", local["name"]).strip()
    bare = _QUOTE_RE.sub(" ", _BRACKETS_RE.sub("", local["name"])).strip() or title
    queries = []
    if bare and artist:
        queries.append(f'track:"{bare}" artist:"{artist}"')
    if title != bare and artist:
        queries.append(f'track:"{title}" artist:"{artist}"')
    plain = f"{artist} {bare}".strip()
    if plain:
        queries.append(plain)
    return queries


def propose(sp: Spotify, local: dict, plays_index: dict) -> list[dict]:
    """Up to MAX_CANDIDATES Spotify tracks that could replace local, best
    first, each with its Last.fm play count."""
    found: dict[str, dict] = {}
    for query in _queries(local):
        results = songs_module.retry_network(lambda query=query: sp.search(q=query, type="track", limit=SEARCH_LIMIT))
        for item in (results.get("tracks") or {}).get("items") or []:
            if item and item.get("uri") and not item.get("is_local"):
                track = songs_module.compact(playlist_cache_module.track_dict(item, None))
                found.setdefault(track["uri"], track)
        if any(score(local, c) >= MIN_SCORE + 40 for c in found.values()):
            break  # a clear match from the precise search - skip the loose one
    ranked = sorted(found.values(), key=lambda c: -score(local, c))
    best = [c for c in ranked if score(local, c) >= MIN_SCORE][:MAX_CANDIDATES]
    for candidate in best:
        candidate["plays"] = songs_module.plays_for(candidate, plays_index)
        candidate["close"] = is_close_match(local, candidate)
    return best


def find_proposals(sp: Spotify, local_files: list[dict], cancel_check: CancelCheck | None = None) -> dict:
    """Searches Spotify for each local file that hasn't been looked up yet
    and saves what it finds (a file with no match is saved too, with no
    candidates, so it isn't searched again). Progress is saved as it goes, so
    a cancelled run carries on where it stopped. Returns {"searched",
    "matched", "unmatched", "already"}."""
    sp = spotify_rate_limit.throttled(sp, cancel_check, min_interval=SEARCH_INTERVAL)
    saved = load()
    todo = [t for t in local_files if t["uri"] not in saved]
    plays_index = songs_module.plays_index()
    matched = 0
    try:
        for done, local in enumerate(todo, 1):
            check_cancelled(cancel_check)
            try:
                candidates = propose(sp, local, plays_index)
            except requests.exceptions.RequestException:
                logger.warning("couldn't search for %s, will try next run", local["name"])
                continue
            matched += bool(candidates)
            with _lock:
                saved = load()
                saved[local["uri"]] = {
                    "local": {k: local.get(k) for k in ("name", "artists", "album", "duration_ms")},
                    "candidates": candidates,
                    "decision": None,
                    "chosen": None,
                }
                _write(saved)
            logger.info(
                "looked up %d/%d local files",
                done,
                len(todo),
                extra={"progress": {"id": "swaps", "name": "Local files", "current": done, "total": len(todo)}},
            )
    finally:
        logger.info("found a Spotify version for %d of %d local files searched", matched, len(todo))
    return {
        "searched": len(todo),
        "matched": matched,
        "unmatched": len(todo) - matched,
        "already": len(local_files) - len(todo),
    }
