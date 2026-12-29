from __future__ import annotations

import logging
import random
import secrets
from bisect import bisect_left

from spotipy import Spotify

from core.cancellation import CancelCheck, check_cancelled
import lastfm.scrobble_history as scrobble_history
import playlists.playlist_cache as playlist_cache_module
import playlists.playlist_filter as playlist_filter_module
import playlists.snapshots as snapshots

logger = logging.getLogger(__name__)

# Playlist Reorder: sorts or shuffles one playlist, previews the result, then
# either reorders the playlist itself or writes the new order to a new
# playlist. Manual only - not a Cascade step.
#
# An order is always a "proposal": a list where proposal[position] is the
# index (into the playlist as it was read) of the track that ends up at that
# position. Working with indexes rather than uris keeps playlists that hold
# the same song twice unambiguous.

ADD_BATCH_SIZE = 100

# field -> label, and the form each sort key's direction reads in.
SORT_FIELDS = {
    "release_date": {"label": "Release date", "asc": "oldest first", "desc": "newest first"},
    "title": {"label": "Title", "asc": "A to Z", "desc": "Z to A"},
    "artist": {"label": "Artist", "asc": "A to Z", "desc": "Z to A"},
    "album": {"label": "Album", "asc": "A to Z", "desc": "Z to A"},
    "genre": {"label": "Genre", "asc": "A to Z", "desc": "Z to A"},
    "popularity": {"label": "Popularity", "asc": "least popular first", "desc": "most popular first"},
    "added_at": {"label": "Date added", "asc": "oldest first", "desc": "newest first"},
    "duration": {"label": "Duration", "asc": "shortest first", "desc": "longest first"},
    "plays": {"label": "Last.fm plays", "asc": "fewest first", "desc": "most first"},
}

SHUFFLE_ALGORITHMS = {
    "random": {
        "label": "Fully random",
        "hint": "Every order is equally likely.",
    },
    "spread_artists": {
        "label": "Spread artists apart",
        "hint": "Random, but the same artist doesn't play back to back where it can be avoided.",
    },
    "album_blocks": {
        "label": "Shuffle albums as blocks",
        "hint": "Albums come in a random order, but each album's songs stay together, in their playlist order.",
    },
    "favour_recent": {
        "label": "Favour recently added",
        "hint": "Random, but newer additions tend to land earlier.",
    },
}

# How strongly "favour recently added" leans towards new tracks: the newest
# track is this many times as likely to go early as the oldest.
RECENCY_MAX_WEIGHT = 5.0


class PlaylistChanged(RuntimeError):
    """The playlist is no longer in the order that was previewed."""


# --- Sorting ---------------------------------------------------------


def _sort_value(track: dict, field: str):
    """The value to sort track by for field, or None if it has none - such
    tracks always go last, whichever direction is chosen."""
    if field == "release_date":
        return track.get("release_date") or None
    if field == "title":
        return (track.get("name") or "").casefold() or None
    if field == "artist":
        artists = (track.get("artists") or "").casefold()
        if artists.startswith("the "):
            artists = artists[4:]
        return artists or None
    if field == "album":
        return (track.get("album") or "").casefold() or None
    if field == "genre":
        genres = track.get("genres") or []
        return genres[0].casefold() if genres else None
    if field == "popularity":
        return track.get("popularity")
    if field == "added_at":
        return track.get("added_at") or None
    if field == "duration":
        return track.get("duration_ms")
    if field == "plays":
        return track.get("plays") or 0
    raise ValueError(f"unknown sort field {field!r}")


def sort_order(tracks: list[dict], keys: list[tuple[str, str]]) -> list[int]:
    """Indexes of tracks in sorted order. keys is [(field, "asc" | "desc"),
    ...], most important first: later keys only break ties in earlier ones,
    and tracks equal on every key keep their original relative order."""
    order = list(range(len(tracks)))
    # One stable sort per key, least important first, so each more
    # important key re-sorts the result without disturbing its ties.
    for field, direction in reversed(keys):
        present = [i for i in order if _sort_value(tracks[i], field) is not None]
        missing = [i for i in order if _sort_value(tracks[i], field) is None]
        present.sort(key=lambda i: _sort_value(tracks[i], field), reverse=direction == "desc")
        order = present + missing
    return order


# --- Shuffling -------------------------------------------------------


def _artist_key(track: dict) -> str:
    return track.get("artist_id") or (track.get("artists") or "").casefold()


def _shuffle_random(tracks: list[dict], rng: random.Random) -> list[int]:
    order = list(range(len(tracks)))
    rng.shuffle(order)
    return order


def _shuffle_spread_artists(tracks: list[dict], rng: random.Random) -> list[int]:
    """Builds the order one track at a time, picking an artist at random
    (the more tracks they have left, the likelier) but never the one just
    played. An artist who needs to go now to still have a chance of not
    ending up back to back with themselves - they have more than half of
    what's left - is picked first."""
    pools: dict[str, list[int]] = {}
    for i in rng.sample(range(len(tracks)), len(tracks)):
        pools.setdefault(_artist_key(tracks[i]), []).append(i)

    order: list[int] = []
    last = None
    remaining = len(tracks)
    while remaining:
        choices = [artist for artist in pools if artist != last]
        forced = [artist for artist in choices if len(pools[artist]) * 2 > remaining]
        if forced:
            artist = forced[0]
        elif choices:
            artist = rng.choices(choices, weights=[len(pools[a]) for a in choices])[0]
        else:
            artist = last  # only one artist left, so there's nothing to avoid
        order.append(pools[artist].pop())
        if not pools[artist]:
            del pools[artist]
        last = artist
        remaining -= 1
    return order


def _shuffle_album_blocks(tracks: list[dict], rng: random.Random) -> list[int]:
    """Songs are on the same album if they share its ID, which holds for a
    soundtrack or compilation with many artists, or its name and artist, as
    Spotify can have the same album under more than one ID."""
    shuffled: list[list[int]] = []
    by_id: dict[str, list[int]] = {}
    by_name: dict[tuple[str, str], list[int]] = {}
    for i, track in enumerate(tracks):
        album_id = track.get("album_id")
        album = (track.get("album") or "").casefold()
        name = (album, _artist_key(track)) if album else None
        block = by_id.get(album_id) or by_name.get(name)
        if block is None:  # a song with no album is a block of its own
            block = []
            shuffled.append(block)
        block.append(i)
        if album_id:
            by_id.setdefault(album_id, block)
        if name:
            by_name.setdefault(name, block)
    rng.shuffle(shuffled)
    return [i for block in shuffled for i in block]


def _shuffle_favour_recent(tracks: list[dict], rng: random.Random) -> list[int]:
    """Weighted random sampling without replacement (Efraimidis-Spirakis):
    each track gets the key random() ** (1 / weight) and the order is the
    keys, largest first."""
    dated = sorted(
        (i for i, t in enumerate(tracks) if t.get("added_at")),
        key=lambda i: tracks[i]["added_at"],
    )
    weights = [1.0] * len(tracks)
    for rank, i in enumerate(dated):
        weights[i] = 1.0 + (RECENCY_MAX_WEIGHT - 1.0) * rank / max(len(dated) - 1, 1)
    keys = [rng.random() ** (1.0 / w) for w in weights]
    return sorted(range(len(tracks)), key=lambda i: keys[i], reverse=True)


_SHUFFLES = {
    "random": _shuffle_random,
    "spread_artists": _shuffle_spread_artists,
    "album_blocks": _shuffle_album_blocks,
    "favour_recent": _shuffle_favour_recent,
}


def shuffle_order(tracks: list[dict], algorithm: str, rng: random.Random) -> list[int]:
    return _SHUFFLES[algorithm](tracks, rng)


# --- Proposals -------------------------------------------------------


def propose(tracks: list[dict], compute) -> list[int]:
    """Runs compute (tracks -> indexes into those tracks) over the tracks
    that can be reordered and slots the result back in. Local files stay
    exactly where they are, so every other track moves around them."""
    movable = [i for i, t in enumerate(tracks) if not t.get("is_local")]
    order = compute([tracks[i] for i in movable])
    proposal = list(range(len(tracks)))
    for slot, k in zip(movable, order):
        proposal[slot] = movable[k]
    return proposal


def build_proposal(
    tracks: list[dict],
    mode: str,
    sort_keys: list[tuple[str, str]] | None = None,
    algorithm: str | None = None,
    seed: int | None = None,
) -> list[int]:
    if mode == "sort":
        keys = sort_keys or []
        return propose(tracks, lambda ts: sort_order(ts, keys))
    rng = random.Random(seed)
    return propose(tracks, lambda ts: shuffle_order(ts, algorithm, rng))


def new_seed() -> int:
    return secrets.randbits(48)


def describe(mode: str, sort_keys: list[tuple[str, str]] | None, algorithm: str | None) -> str:
    """What was done, for a playlist name and the preview, e.g. "sorted by
    genre (A to Z), then release date (newest first)"."""
    if mode == "shuffle":
        return f"shuffled ({SHUFFLE_ALGORITHMS[algorithm]['label'].lower()})"
    parts = [
        f"{SORT_FIELDS[field]['label'].lower()} ({SORT_FIELDS[field][direction]})"
        for field, direction in sort_keys or []
    ]
    return "sorted by " + ", then ".join(parts)


# --- Reading ---------------------------------------------------------


def _plays_by_track() -> dict[tuple[str, str], int]:
    plays: dict[tuple[str, str], int] = {}
    for artist, name, count in scrobble_history.track_plays():
        key = (artist.strip().casefold(), name.strip().casefold())
        plays[key] = plays.get(key, 0) + count
    return plays


def attach_plays(tracks: list[dict]) -> None:
    """Sets track["plays"] - all-time Last.fm scrobbles of the same artist
    and title. Matches on the first artist (Last.fm lists one). A name can
    itself contain a comma ("Tyler, The Creator"), so failing that, longer
    and longer runs of the comma-separated artist string are tried."""
    plays = _plays_by_track()
    for track in tracks:
        name = (track.get("name") or "").strip().casefold()
        parts = (track.get("artists") or "").strip().casefold().split(", ")
        runs = (", ".join(parts[: end + 1]) for end in range(len(parts)))
        track["plays"] = next((plays[(a, name)] for a in runs if (a, name) in plays), 0)


def read_playlist(
    sp: Spotify,
    playlist_id: str,
    sort_keys: list[tuple[str, str]] | None,
    cancel_check: CancelCheck | None = None,
) -> dict:
    """{"id", "name", "tracks"} with genres and play counts attached if a
    sort key needs them. The tracks are copies, so the playlist cache isn't
    touched by the extra fields."""
    playlist = playlist_cache_module.get_playlist(sp, playlist_id, cancel_check)
    tracks = [dict(t) for t in playlist["tracks"]]
    fields = {field for field, _ in sort_keys or []}
    if "genre" in fields:
        playlist_filter_module.attach_genres(sp, tracks, [{"field": "genre"}], cancel_check)
    if "plays" in fields:
        scrobble_history.sync(cancel_check)
        attach_plays(tracks)
    return {"id": playlist_id, "name": playlist["name"], "tracks": tracks}


# --- Applying --------------------------------------------------------


def _longest_increasing_subsequence(values: list[int]) -> set[int]:
    """The values (not positions) of one longest strictly increasing
    subsequence of values."""
    tails: list[int] = []  # tails[k]: position of the smallest tail of a run of k + 1
    tail_values: list[int] = []
    parent: list[int | None] = []
    for pos, value in enumerate(values):
        k = bisect_left(tail_values, value)
        parent.append(tails[k - 1] if k else None)
        if k == len(tails):
            tails.append(pos)
            tail_values.append(value)
        else:
            tails[k] = pos
            tail_values[k] = value
    result: set[int] = set()
    pos = tails[-1] if tails else None
    while pos is not None:
        result.add(values[pos])
        pos = parent[pos]
    return result


def plan_moves(proposal: list[int]) -> list[tuple[int, int]]:
    """The single-track moves, as (range_start, insert_before) in the form
    Spotify's reorder call takes, that turn the playlist in its current
    order into the proposal.

    A longest run of tracks already in the right order relative to each
    other stays put; every other track is moved to just after the track
    that should come before it. That's the fewest moves of one track each
    there can be - a handful for a lightly sorted playlist, close to one
    per track for a full shuffle."""
    stay = _longest_increasing_subsequence(proposal)
    work = list(range(len(proposal)))
    moves: list[tuple[int, int]] = []
    for position, track in enumerate(proposal):
        if track in stay:
            continue
        start = work.index(track)
        before = work.index(proposal[position - 1]) + 1 if position else 0
        if start == before:
            continue
        moves.append((start, before))
        work.pop(start)
        work.insert(before - 1 if start < before else before, track)
    if work != proposal:
        raise RuntimeError("Couldn't work out how to move the tracks into the new order.")
    return moves


def _total_items(sp: Spotify, playlist_id: str) -> int:
    return (sp.playlist(playlist_id, fields="tracks.total").get("tracks") or {}).get("total") or 0


def reorder_in_place(
    sp: Spotify,
    playlist_id: str,
    expected_uris: list[str],
    proposal: list[int],
    cancel_check: CancelCheck | None = None,
) -> dict:
    """Reorders the playlist itself into the proposal, moving tracks with
    Spotify's reorder call (rather than replacing the playlist's contents)
    so every track keeps its "date added". The playlist is snapshotted
    first, so it can be rolled back from the Snapshots page.

    expected_uris is the playlist's order as the proposal was made; if it's
    different now, PlaylistChanged is raised and nothing is touched.
    Returns {"moves", "snapshot"}."""
    current = snapshots.current_state(sp, playlist_id, cancel_check)
    tracks = current["tracks"]
    if [t["uri"] for t in tracks] != expected_uris:
        raise PlaylistChanged("The playlist has changed since the preview.")
    if _total_items(sp, playlist_id) != len(tracks):
        raise RuntimeError(
            "This playlist has unavailable items, so positions in the app don't match "
            "Spotify's and it can't be safely reordered in place. Write it to a new playlist instead."
        )

    moves = plan_moves(proposal)
    snapshot = snapshots.record(playlist_id, current["name"], tracks, "pre_reorder")
    logger.info("reordering '%s': %d move(s) needed", current["name"], len(moves))
    try:
        for done, (start, before) in enumerate(moves, 1):
            check_cancelled(cancel_check)
            sp.playlist_reorder_items(playlist_id, range_start=start, insert_before=before, range_length=1)
            logger.info(
                "moved %d/%d",
                done,
                len(moves),
                extra={
                    "progress": {
                        "id": playlist_id,
                        "name": current["name"],
                        "current": done,
                        "total": len(moves),
                    }
                },
            )
    except Exception as exc:
        playlist_cache_module.invalidate(playlist_id)
        raise RuntimeError(
            f"Stopped partway through ({exc}). The playlist is partly reordered; as it was "
            f"before, it's saved as a snapshot ({snapshot['taken_at']}), so you can roll it back "
            "from the Snapshots page."
        ) from exc

    try:
        playlist_cache_module.refresh_after_mutation(sp, playlist_id, [tracks[i] for i in proposal])
    except Exception:
        playlist_cache_module.invalidate(playlist_id)
        logger.warning(
            "playlist %s reordered, but refreshing the cache afterwards failed - it'll self-correct on the next read",
            playlist_id,
            exc_info=True,
        )
    return {"moves": len(moves), "snapshot": snapshot}


def write_to_new_playlist(
    sp: Spotify,
    name: str,
    tracks: list[dict],
    proposal: list[int],
    cancel_check: CancelCheck | None = None,
) -> dict:
    """Creates a private playlist called name holding the tracks in the
    proposal's order. Local files are left out (the Web API can't add them).
    Returns {"id", "name", "added", "local_skipped"}."""
    ordered = [tracks[i] for i in proposal]
    addable = [t for t in ordered if not t.get("is_local")]
    playlist_id = playlist_filter_module.create_playlist(sp, name)
    for start in range(0, len(addable), ADD_BATCH_SIZE):
        check_cancelled(cancel_check)
        sp.playlist_add_items(playlist_id, [t["uri"] for t in addable[start : start + ADD_BATCH_SIZE]])
        logger.info("added %d/%d to '%s'", min(start + ADD_BATCH_SIZE, len(addable)), len(addable), name)
    return {
        "id": playlist_id,
        "name": name,
        "added": len(addable),
        "local_skipped": len(ordered) - len(addable),
    }
