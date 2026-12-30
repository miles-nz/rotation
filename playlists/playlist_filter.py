from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone

from spotipy import Spotify

from core.cancellation import CancelCheck, check_cancelled
from core.local_year import current_year
from lastfm import resolve_cache
import playlists.duplicates as duplicates_module
import playlists.playlist_cache as playlist_cache_module

ADD_BATCH_SIZE = 100

# Strips trailing version qualifiers like "(Single Version)", "[Live]", or
# "- Remastered 2011", for Find More Like This, where any version of a song you
# know counts as that song. To tell versions apart, use Duplicate Finder's
# _release_title.
_BRACKETED_SUFFIX_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]\s*$")
_DASH_SUFFIX_RE = re.compile(r"\s+-\s+[^-]+$")

logger = logging.getLogger(__name__)

FIELD_OPERATORS = {
    "added_date": ["within_last", "older_than", "is", "before", "after", "between"],
    "release_year": ["is", "is_this_year", "before", "after", "between"],
    "popularity": ["at_least", "at_most"],
    "duration": ["at_least", "at_most"],
    "explicit": ["is"],
    "artist": ["contains"],
    "track_name": ["contains"],
    "genre": ["contains"],
}

_UNIT_DAYS = {"days": 1, "weeks": 7, "months": 30}

# Local files are never scored/tagged by Spotify's catalog, so these fields
# are always None/False for them - never real data. Treating that as "does
# match" keeps a local track from being auto-flagged for removal by a
# cleanup rule it has no real basis to fail, while still letting it be
# selected by any other criterion in the same rule (e.g. artist/track_name).
# Local files have no resolvable artist id either, so genre joins this set.
_SPOTIFY_ONLY_FIELDS = {"popularity", "release_year", "explicit", "genre"}


def _cutoff_datetime(value: str, unit: str) -> datetime:
    days = int(value) * _UNIT_DAYS[unit]
    return datetime.now(timezone.utc) - timedelta(days=days)


def _parse_added_at(added_at: str | None) -> datetime | None:
    if not added_at:
        return None
    try:
        return datetime.fromisoformat(added_at.replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_year(release_date: str | None) -> int | None:
    if not release_date:
        return None
    try:
        return int(release_date[:4])
    except ValueError:
        return None


def matches_criterion(
    track: dict, field: str, operator: str, value: str, value2: str | None
) -> bool:
    if track.get("is_local") and field in _SPOTIFY_ONLY_FIELDS:
        return True
    if field == "added_date":
        added_dt = _parse_added_at(track.get("added_at"))
        if added_dt is None:
            return False
        if operator in ("within_last", "older_than"):
            cutoff = _cutoff_datetime(value, value2)
            if operator == "within_last":
                return added_dt >= cutoff
            return added_dt < cutoff
        added_date = added_dt.date()
        target = date.fromisoformat(value)
        if operator == "is":
            return added_date == target
        if operator == "before":
            return added_date < target
        if operator == "after":
            return added_date > target
        if operator == "between":
            target2 = date.fromisoformat(value2)
            lo, hi = sorted((target, target2))
            return lo <= added_date <= hi
        return False
    elif field == "release_year":
        year = track["release_year"]
        if year is None:
            return False
        if operator == "is_this_year":
            return year == current_year()
        target = int(value)
        if operator == "is":
            return year == target
        if operator == "before":
            return year < target
        if operator == "after":
            return year > target
        if operator == "between":
            target2 = int(value2)
            lo, hi = sorted((target, target2))
            return lo <= year <= hi
    elif field == "popularity":
        popularity = track["popularity"]
        if popularity is None:
            return False
        target = int(value)
        if operator == "at_least":
            return popularity >= target
        if operator == "at_most":
            return popularity <= target
    elif field == "duration":
        duration_ms = track.get("duration_ms")
        if duration_ms is None:
            return False
        target = int(value)
        duration_seconds = duration_ms / 1000
        if operator == "at_least":
            return duration_seconds >= target
        if operator == "at_most":
            return duration_seconds <= target
    elif field == "explicit":
        return track["explicit"] == (value == "yes")
    elif field == "artist":
        return value.lower() in track["artists"].lower()
    elif field == "track_name":
        return value.lower() in track["name"].lower()
    elif field == "genre":
        return any(value.lower() in g.lower() for g in track.get("genres") or [])
    return False


def matches_all_criteria(track: dict, criteria: list[dict]) -> bool:
    return all(
        matches_criterion(track, c["field"], c["operator"], c["value"], c.get("value2"))
        for c in criteria
    )


def find_matches_from_tracks(
    source_playlists: list[dict],
    criteria: list[dict],
) -> list[dict]:
    """source_playlists: [{"id": ..., "name": ..., "tracks": [...]}, ...]
    with already-fetched tracks. criteria: [{"field", "operator", "value",
    "value2"}, ...] - a track must match every criterion.

    Returns matching tracks, deduped by uri across source playlists and
    ordered by source playlist: all matches from the first playlist (in
    that playlist's order), then any new matches from the second playlist,
    and so on: [{"uri", "name", "artists", "duration_ms", "genres"}] -
    "genres" is only present when a genre criterion was actually resolved
    (see attach_genres), otherwise None.
    """
    seen: dict[str, dict] = {}

    for playlist in source_playlists:
        for track in playlist["tracks"]:
            if track["uri"] in seen:
                continue
            if matches_all_criteria(track, criteria):
                seen[track["uri"]] = {
                    "uri": track["uri"],
                    "name": track["name"],
                    "artists": track["artists"],
                    "duration_ms": track.get("duration_ms"),
                    "genres": track.get("genres"),
                }

    matches = list(seen.values())
    logger.info(
        "found %d matching track(s) across %d source playlist(s)",
        len(matches),
        len(source_playlists),
    )
    return matches


def _needs_genres(criteria: list[dict]) -> bool:
    return any(c["field"] == "genre" for c in criteria)


def _fetch_genres(
    sp: Spotify, artist_ids: list[str], cancel_check: CancelCheck | None
) -> dict[str, list[str]]:
    """Batch genre lookup, keyed by Spotify artist id - shares the same
    on-disk cache lastfm/most_played.py's own genre lookup already
    populates, since it's the same data (artist id -> genre tags)."""
    cache = resolve_cache.load("artist_genres")
    ids = [aid for aid in dict.fromkeys(artist_ids) if aid]
    missing = [aid for aid in ids if aid not in cache]
    if missing:
        for chunk in _chunks(missing, 50):
            for a in sp.artists(chunk)["artists"]:
                if a:
                    cache[a["id"]] = {"genres": a.get("genres") or []}
            check_cancelled(cancel_check)
        resolve_cache.save("artist_genres", cache)
    return {aid: cache.get(aid, {}).get("genres", []) for aid in ids}


def attach_genres(
    sp: Spotify,
    tracks: list[dict],
    criteria: list[dict],
    cancel_check: CancelCheck | None = None,
) -> None:
    """Sets track["genres"] for every track in tracks, if - and only if -
    criteria actually filters on genre (an unnecessary sp.artists() batch
    is pure waste otherwise). No-op for tracks without an artist_id (local
    files)."""
    if not _needs_genres(criteria):
        return
    artist_ids = [t["artist_id"] for t in tracks if t.get("artist_id")]
    genres_by_id = _fetch_genres(sp, artist_ids, cancel_check)
    for track in tracks:
        track["genres"] = genres_by_id.get(track.get("artist_id"), [])


def find_matches(
    sp: Spotify,
    source_playlist_ids: list[str],
    criteria: list[dict],
    cancel_check: CancelCheck | None = None,
) -> list[dict]:
    playlists = playlist_cache_module.get_playlists(sp, source_playlist_ids, cancel_check)
    fetched = [
        {"id": pid, "name": playlists[pid]["name"], "tracks": playlists[pid]["tracks"]}
        for pid in source_playlist_ids
    ]
    for playlist in fetched:
        attach_genres(sp, playlist["tracks"], criteria, cancel_check)
    return find_matches_from_tracks(fetched, criteria)


def get_playlist_track_uris(
    sp: Spotify, playlist_id: str, cancel_check: CancelCheck | None = None
) -> set[str]:
    tracks = playlist_cache_module.get_playlist(sp, playlist_id, cancel_check)["tracks"]
    return {t["uri"] for t in tracks}


def exclude_existing(matches: list[dict], existing_uris: set[str]) -> list[dict]:
    return [m for m in matches if m["uri"] not in existing_uris]


def get_playlist_track_details(
    sp: Spotify, playlist_id: str, cancel_check: CancelCheck | None = None
) -> list[dict]:
    """Like get_playlist_track_uris but also returns name/artists, for the
    "check for similar versions" comparison."""
    tracks = playlist_cache_module.get_playlist(sp, playlist_id, cancel_check)["tracks"]
    return [{"uri": t["uri"], "name": t["name"], "artists": t["artists"]} for t in tracks]


def _normalize_title(title: str) -> str:
    cleaned = title.strip().lower()
    previous = None
    while previous != cleaned:
        previous = cleaned
        cleaned = _BRACKETED_SUFFIX_RE.sub("", cleaned).strip()
    return _DASH_SUFFIX_RE.sub("", cleaned).strip()


def _primary_artist(artists: str) -> str:
    return artists.split(",")[0].strip().lower()


def find_similar_versions(
    matches: list[dict], destination_tracks: list[dict]
) -> dict[str, list[dict]]:
    """For each match, finds tracks already in the destination with the same
    primary artist and title but a different uri - i.e. likely the same song
    on a different release. Titles are compared as Duplicate Finder does, so a
    remaster matches but a live version or remix is a different song. Only
    matches with at least one hit are included:
    {match_uri: [{"uri", "name", "artists"}, ...]}
    """
    by_key: dict[tuple[str, str], list[dict]] = {}
    for track in destination_tracks:
        key = (_primary_artist(track["artists"]), duplicates_module._release_title(track["name"]))
        by_key.setdefault(key, []).append(track)

    result: dict[str, list[dict]] = {}
    for match in matches:
        key = (_primary_artist(match["artists"]), duplicates_module._release_title(match["name"]))
        candidates = [t for t in by_key.get(key, []) if t["uri"] != match["uri"]]
        if candidates:
            result[match["uri"]] = candidates
    return result


def resolve_destination(sp: Spotify, destination: dict) -> dict:
    """destination (any dict with a "destination_mode", such as a cascade
    step) with "this_year" turned into the playlist it means today: the one
    you own named after the current year or, if there isn't one yet, a new
    playlist with that name - only created once tracks are added to it. Any
    other mode is returned unchanged. Call it when a scan runs rather than
    when its settings are saved, so a saved default follows the year."""
    if destination["destination_mode"] != "this_year":
        return destination

    name = str(current_year())
    user_id = sp.current_user()["id"]
    results = sp.current_user_playlists(limit=50)
    while results:
        for playlist in results["items"]:
            if (
                playlist
                and playlist["name"].strip() == name
                and (playlist.get("owner") or {}).get("id") == user_id
            ):
                return {
                    **destination,
                    "destination_mode": "existing",
                    "destination_playlist_id": playlist["id"],
                    "destination_playlist_name": playlist["name"],
                }
        results = sp.next(results) if results.get("next") else None
    logger.info("no playlist named '%s' yet, so matches would go to a new one", name)
    return {**destination, "destination_mode": "new", "destination_name": name}


def create_playlist(sp: Spotify, name: str) -> str:
    user_id = sp.current_user()["id"]
    playlist = sp.user_playlist_create(user_id, name, public=False)
    logger.info("created playlist '%s' (%s)", name, playlist["id"])
    return playlist["id"]


def _chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def add_new_tracks_to_playlist(
    sp: Spotify,
    playlist_id: str,
    uris: list[str],
    existing_uris,
    track_details: list[dict] | None = None,
    current_tracks: list[dict] | None = None,
) -> tuple[int, int, int]:
    """Adds uris not already in existing_uris. Returns (added, skipped,
    local_skipped).

    track_details, when the caller already has full track dicts for the
    uris being added (e.g. cascade, which keeps them in its own playlist
    cache), avoids an extra Spotify lookup when refreshing the on-disk
    cache afterwards. current_tracks, the playlist's full track list when
    the caller has just read it, likewise saves reading it again.

    local_skipped counts uris that matched but were never attempted: the
    Web API has no way to add a local file to a playlist at all (only read,
    reorder, or remove ones already there), so these are excluded up front
    rather than sent to Spotify to fail."""
    not_existing = [uri for uri in uris if uri not in existing_uris]
    to_add = [uri for uri in not_existing if not uri.startswith("spotify:local:")]
    local_skipped = len(not_existing) - len(to_add)
    skipped = len(uris) - len(not_existing)

    if current_tracks is None and to_add:
        current_tracks = playlist_cache_module.get_playlist(sp, playlist_id)["tracks"]

    batches = list(_chunks(to_add, ADD_BATCH_SIZE))
    for i, batch in enumerate(batches, start=1):
        logger.info(
            "adding %d/%d track(s) to playlist %s (batch %d/%d)",
            len(batch),
            len(to_add),
            playlist_id,
            i,
            len(batches),
        )
        sp.playlist_add_items(playlist_id, batch)

    if to_add:
        # The add itself already succeeded above; nothing from here on
        # should turn into an exception that makes it look like it failed.
        # Worst case some housekeeping step doesn't complete and the cache
        # stays stale until it self-heals on the next read (snapshot_id
        # won't match) or a later invalidate call.
        try:
            details_by_uri = (
                {t["uri"]: t for t in track_details}
                if track_details is not None
                else playlist_cache_module.track_details_for_uris(sp, to_add)
            )
            unresolved = set(to_add) - details_by_uri.keys()
            if unresolved:
                # Can't build a complete post-add track list, so don't cache
                # an undercount with false confidence - invalidate instead
                # and let the next read do a full, honest re-fetch.
                logger.warning(
                    "playlist %s: couldn't resolve metadata for %d added track(s), "
                    "invalidating cache instead of saving an incomplete one: %s",
                    playlist_id,
                    len(unresolved),
                    ", ".join(sorted(unresolved)),
                )
                playlist_cache_module.invalidate(playlist_id)
            else:
                current_uris = {t["uri"] for t in current_tracks}
                new_tracks = [
                    details_by_uri[uri] for uri in to_add if uri not in current_uris
                ]
                playlist_cache_module.refresh_after_mutation(
                    sp, playlist_id, current_tracks + new_tracks
                )
        except Exception:
            logger.warning(
                "playlist %s: %d track(s) added, but refreshing the cache afterwards "
                "failed - it'll self-correct on the next read",
                playlist_id,
                len(to_add),
                exc_info=True,
            )

    return len(to_add), skipped, local_skipped


def add_tracks_to_playlist(sp: Spotify, playlist_id: str, uris: list[str]) -> tuple[int, int, int]:
    """Adds uris not already present in the playlist. Returns (added, skipped,
    local_skipped)."""
    existing = get_playlist_track_uris(sp, playlist_id)
    return add_new_tracks_to_playlist(sp, playlist_id, uris, existing)
