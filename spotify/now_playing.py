from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict

from spotipy import Spotify, SpotifyException

import playlists.playlist_cache as playlist_cache_module

# What the homepage shows: the song playing now on any of your devices, or
# the last one played when nothing is. The page asks every few seconds
# (less often in the background), so each answer costs as few Spotify calls
# as possible - one while something is playing.

# The last played song only changes by playing something, which the state
# call notices first, so it isn't asked for again this soon.
_LAST_PLAYED_SECONDS = 300
_MAX_REMEMBERED = 50

_lock = threading.Lock()
_last_played: tuple[float, dict | None] | None = None  # (when fetched, the state)

# Full track dicts for the songs shown lately, by uri. The page sends back
# only a uri when it asks about a song or changes something, and only a song
# it was shown is accepted.
_shown: OrderedDict[str, dict] = OrderedDict()


def _remember(track: dict) -> None:
    with _lock:
        _shown[track["uri"]] = track
        _shown.move_to_end(track["uri"])
        while len(_shown) > _MAX_REMEMBERED:
            _shown.popitem(last=False)


def shown_track(uri: str) -> dict | None:
    """The track dict (see playlist_cache.track_dict) of a song the page was
    shown, or None."""
    with _lock:
        return _shown.get(uri)


_CREDIT_RE = re.compile(r"\s*[(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s([^)\]]*)[)\]]", re.I)


def _short_title(name: str, artists: list[str]) -> str:
    """The title without a "(feat. X, Y & Z)" that only repeats artists shown
    beside it. A credit naming anyone else stays."""

    def replace(credit: re.Match) -> str:
        left = credit.group(1).casefold()
        for artist in sorted(artists, key=len, reverse=True):
            left = left.replace(artist.casefold(), " ")
        return credit.group(0) if re.sub(r"\band\b|[\s,&+/]", "", left) else ""

    return _CREDIT_RE.sub(replace, name).strip() or name


def _image(images: list[dict] | None) -> str | None:
    return images[0]["url"] if images else None


def _song(item: dict) -> dict:
    """The parts of a Spotify track the page shows, remembering the rest."""
    _remember(playlist_cache_module.track_dict(item, None))
    album = item.get("album") or {}
    artists = [a["name"] for a in item.get("artists") or []]
    return {
        "kind": "song",
        "uri": item["uri"],
        "name": item["name"],
        "title": _short_title(item["name"], artists),
        "artists": ", ".join(artists),
        "album": album.get("name") or "",
        "year": (album.get("release_date") or "")[:4],
        "release_date": album.get("release_date"),
        "image_url": _image(album.get("images")),
        "duration_ms": item.get("duration_ms"),
    }


def _episode(item: dict) -> dict:
    show = item.get("show") or {}
    return {
        "kind": "episode",
        "uri": item["uri"],
        "name": item["name"],
        "title": item["name"],
        "artists": show.get("name") or "",
        "album": "",
        "year": "",
        "image_url": _image(item.get("images") or show.get("images")),
        "duration_ms": item.get("duration_ms"),
    }


def _get_last_played(sp: Spotify) -> dict:
    global _last_played
    with _lock:
        cached = _last_played
    if cached is not None and time.monotonic() - cached[0] < _LAST_PLAYED_SECONDS:
        state = cached[1]
    else:
        items = (sp.current_user_recently_played(limit=1) or {}).get("items") or []
        item = items[0].get("track") if items else None
        state = (
            {"status": "last", "track": _song(item), "played_at": items[0].get("played_at")}
            if item and item.get("uri")
            else {"status": "none"}
        )
        with _lock:
            _last_played = (time.monotonic(), state)
    return state


def get_state(sp: Spotify) -> dict:
    """What's playing, as one of:

    {"status": "playing" | "paused", "track", "progress_ms", "device"}
    {"status": "last", "track", "played_at"} - nothing playing
    {"status": "unknown", "device"} - playing something Spotify doesn't name,
        like an advert
    {"status": "none"} - nothing playing or played lately

    "track" is {"kind": "song" | "episode", "uri", "name", "artists", "album",
    "year", "image_url", "duration_ms"}."""
    global _last_played
    playback = sp.current_playback(additional_types="track,episode")
    item = (playback or {}).get("item")
    playing = bool((playback or {}).get("is_playing"))
    if not playing and not item:
        return _get_last_played(sp)

    with _lock:
        _last_played = None
    device = (playback.get("device") or {}).get("name")
    if not item or not item.get("uri"):
        return {"status": "unknown", "device": device}
    return {
        "status": "playing" if playing else "paused",
        "track": _episode(item) if item.get("type") == "episode" else _song(item),
        "progress_ms": playback.get("progress_ms") or 0,
        "device": device,
    }


CONTROLS = {
    "play": lambda sp: sp.start_playback(),
    "pause": lambda sp: sp.pause_playback(),
    "next": lambda sp: sp.next_track(),
    "previous": lambda sp: sp.previous_track(),
}


def playback_error(exc: SpotifyException) -> str:
    """What to tell the user when Spotify refuses a playback request."""
    reason = (getattr(exc, "reason", None) or "").upper()
    if exc.http_status == 404 or reason == "NO_ACTIVE_DEVICE":
        return "No active Spotify device. Start playing something in Spotify on a phone or computer, then try again."
    if reason == "PREMIUM_REQUIRED":
        return "Controlling playback from here needs Spotify Premium."
    if exc.http_status in (401, 403):
        return "Spotify wouldn't allow that just now. If it keeps happening, log out and log in again."
    return f"Spotify couldn't do that ({exc.http_status})."
