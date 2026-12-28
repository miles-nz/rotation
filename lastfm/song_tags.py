from __future__ import annotations

import logging
import threading
import time

import lastfm.lastfm_client as lastfm_client
import lastfm.resolve_cache as resolve_cache

logger = logging.getLogger(__name__)

# A song's Last.fm tags, for the homepage. Most songs have none of their own,
# so the artist's stand in for them. Both are kept on disk, so a song or artist
# heard lately needs no Last.fm call.
KEEP_SECONDS = 30 * 86400
SHOWN = 3
_FETCHED = 10  # more than are shown, since some are left out

# Common tags that say something about the listener, not the music.
_NOT_ABOUT_THE_MUSIC = {"seenlive", "favorites", "favourites", "favorite", "favourite"}

_lock = threading.Lock()


def _letters(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _saved_or_fetched(key: str, fetch) -> list[str]:
    with _lock:
        entry = resolve_cache.load("tags").get(key)
    if entry and time.time() - entry["fetched"] < KEEP_SECONDS:
        return entry["value"]
    try:
        tags = fetch()
    except RuntimeError as exc:
        # Error 6 is a song or artist Last.fm doesn't know: worth keeping,
        # unlike a rate limit or an outage.
        if not str(exc).startswith("Last.fm API error 6:"):
            raise
        tags = []
    with _lock:
        saved = resolve_cache.load("tags")
        saved[key] = {"fetched": time.time(), "value": tags}
        resolve_cache.save("tags", saved)
    return tags


def _worth_showing(tags: list[str], names: list[str]) -> list[str]:
    """The first few tags, without repeats ("Hip-Hop" and "hip hop") or ones
    that only name the song, album or artist."""
    seen = {_letters(name) for name in names} | _NOT_ABOUT_THE_MUSIC | {""}
    shown = []
    for tag in tags:
        letters = _letters(tag)
        if letters not in seen:
            seen.add(letters)
            shown.append(tag)
    return shown[:SHOWN]


def for_song(track: dict) -> list[str]:
    """The tags to show for a track (see playlist_cache.track_dict), most used
    first. Raises if Last.fm can't be reached."""
    artists = track.get("artist_names") or [track["artists"]]
    artist, title = artists[0], track["name"]
    if not artist:
        return []
    names = [*artists, title, track.get("album") or ""]
    own = _saved_or_fetched(
        resolve_cache.track_key(artist, title), lambda: lastfm_client.get_track_tags(artist, title, _FETCHED)
    )
    return _worth_showing(own, names) or _worth_showing(
        _saved_or_fetched(resolve_cache.artist_key(artist), lambda: lastfm_client.get_artist_tags(artist, _FETCHED)),
        names,
    )
