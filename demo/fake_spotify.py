"""A Spotify that lives in memory. It has the calls the app makes, under the
same names and with the same answers as spotipy's client, and changing a
playlist really changes it.

When the app starts using another call, add it here. Until then the test
server stops with an error that names it.
"""

from __future__ import annotations

import json
import re
import threading
import time

from spotipy import SpotifyException

from library import ME, Library, _iso

_FIELD_RE = re.compile(r'(track|artist|album):"([^"]*)"')


def _error(status: int, message: str, reason: str | None = None, headers: dict | None = None) -> SpotifyException:
    return SpotifyException(status, -1, message, reason=reason, headers=headers)


def _last_part(uri_or_id: str) -> str:
    return uri_or_id.split(":")[-1]


def _check_size(items: list, most: int) -> None:
    if len(items) > most:
        raise _error(400, f"Too many at once: {len(items)}, and Spotify takes {most}")


class FakeSpotify:
    def __init__(self, library: Library):
        self._library = library
        self._lock = threading.RLock()
        self._by_id = {t["id"]: t for t in library.tracks.values() if t["id"]}
        # Playback. "play" is one of controls.PLAY; the queue only matters
        # while it's "playing", "paused" or "gone".
        self.play = "playing"
        self._queue = [e["track"] for e in library.playlist_named("Everything")["entries"]]
        self._position = 0
        self._at_ms = 60_000
        self._since = time.time()

    # --- Paging ---

    def _page(self, call: str, items: list, limit: int, offset: int, most: int = 50, **args) -> dict:
        if not 1 <= limit <= most:
            raise _error(400, f"Invalid limit {limit}, the most is {most}")
        more = offset + limit < len(items)
        return {
            "items": items[offset : offset + limit], "total": len(items), "limit": limit, "offset": offset,
            "next": json.dumps([call, {**args, "limit": limit, "offset": offset + limit}]) if more else None,
        }

    def next(self, result):
        if not result.get("next"):
            return None
        call, args = json.loads(result["next"])
        return getattr(self, call)(**args)

    # --- Looking things up ---

    def current_user(self):
        return {"id": ME, "display_name": "Test Listener", "uri": f"spotify:user:{ME}", "type": "user"}

    def track(self, track_id, market=None):
        found = self._by_id.get(_last_part(track_id))
        if found is None:
            raise _error(404, "Resource not found")
        return found

    def tracks(self, tracks, market=None):
        _check_size(tracks, 50)
        return {"tracks": [self._by_id.get(_last_part(t)) for t in tracks]}

    def artists(self, artists):
        _check_size(artists, 50)
        return {"artists": [self._library.artists.get(_last_part(a)) for a in artists]}

    def album(self, album_id, market=None):
        album = self._library.albums.get(_last_part(album_id))
        if album is None:
            raise _error(404, "Resource not found")
        return {**album, "tracks": self.album_tracks(album["id"])}

    def albums(self, albums, market=None):
        _check_size(albums, 20)
        known = self._library.albums
        return {"albums": [self.album(a) if _last_part(a) in known else None for a in albums]}

    def album_tracks(self, album_id, limit=50, offset=0, market=None):
        album_id = _last_part(album_id)
        if album_id not in self._library.album_tracks:
            raise _error(404, "Resource not found")
        # Spotify leaves these out here.
        tracks = [
            {k: v for k, v in t.items() if k not in ("album", "popularity")} for t in self._library.album_tracks[album_id]
        ]
        return self._page("album_tracks", tracks, limit, offset, album_id=album_id)

    def artist_albums(self, artist_id, album_type=None, include_groups=None, country=None, limit=20, offset=0):
        artist_id = _last_part(artist_id)
        groups = (include_groups or album_type or "album,single").split(",")
        albums = [
            a for a in self._library.albums.values() if a["artists"][0]["id"] == artist_id and a["album_type"] in groups
        ]
        albums.sort(key=lambda a: a["release_date"], reverse=True)
        return self._page("artist_albums", albums, limit, offset, artist_id=artist_id, include_groups=include_groups)

    def search(self, q, limit=10, offset=0, type="track", market=None):
        fields = {name: text.casefold() for name, text in _FIELD_RE.findall(q)}
        words = _FIELD_RE.sub(" ", q).casefold().split()
        pools = {
            "track": [t for t in self._by_id.values()],
            "album": list(self._library.albums.values()),
            "artist": list(self._library.artists.values()),
        }

        def rank(item: dict) -> int | None:
            """0 for an exact match, 1 for a partial one, None for neither."""
            name = item["name"].casefold()
            artists = [a["name"].casefold() for a in item.get("artists") or [item]]
            album = item["album"]["name"].casefold() if "album" in item else name
            exact = True
            for field, wanted in fields.items():
                values = {"track": [name], "artist": artists, "album": [album]}[field]
                if not any(wanted in value for value in values):
                    return None
                exact = exact and wanted in values
            everything = " ".join([name, album, *artists])
            if not all(word in everything for word in words):
                return None
            return 0 if exact and " ".join(words) in ("", name) else 1

        found = {}
        for kind in type.split(","):
            ranked = [(rank(item), item) for item in pools[kind]]
            matches = [item for r, item in sorted((x for x in ranked if x[0] is not None), key=lambda x: x[0])]
            found[f"{kind}s"] = self._page("search", matches, limit, offset, q=q, type=kind)
        return found

    # --- Playlists ---

    def _get(self, playlist_id: str) -> dict:
        playlist = self._library.playlists.get(_last_part(playlist_id))
        if playlist is None:
            raise _error(404, "Resource not found")
        return playlist

    def _mine(self, playlist_id: str) -> dict:
        playlist = self._get(playlist_id)
        if playlist["owner"] != ME:
            raise _error(403, "You cannot modify a playlist you don't own")
        return playlist

    def _describe(self, playlist: dict) -> dict:
        images = next((e["track"]["album"]["images"] for e in playlist["entries"] if e["track"]["album"]["images"]), [])
        return {
            "id": playlist["id"], "uri": f"spotify:playlist:{playlist['id']}", "type": "playlist", "name": playlist["name"],
            "description": playlist["description"], "public": playlist["public"], "collaborative": False,
            "owner": {"id": playlist["owner"], "display_name": playlist["owner"]}, "snapshot_id": playlist["snapshot_id"],
            "images": images, "tracks": {"total": len(playlist["entries"])},
        }

    def _changed(self, playlist: dict) -> dict:
        playlist["snapshot_id"] = self._library.new_snapshot_id()
        return {"snapshot_id": playlist["snapshot_id"]}

    def _entries_for(self, uris: list[str]) -> list[dict]:
        _check_size(uris, 100)
        if any(uri.startswith("spotify:local:") for uri in uris):
            raise _error(400, "Local files can't be added")
        now = _iso(time.time())
        return [{"added_at": now, "track": self.track(uri)} for uri in uris]

    def current_user_playlists(self, limit=50, offset=0):
        listed = [self._describe(p) for p in self._library.playlists.values()]
        return self._page("current_user_playlists", listed, limit, offset)

    def playlist(self, playlist_id, fields=None, market=None, additional_types=("track",)):
        return self._describe(self._get(playlist_id))

    def playlist_items(
        self, playlist_id, fields=None, limit=50, offset=0, market=None, additional_types=("track", "episode")
    ):
        # Under "item" since February 2026, "track" before.
        entries = [{"added_at": e["added_at"], "item": e["track"]} for e in self._get(playlist_id)["entries"]]
        return self._page("playlist_items", entries, limit, offset, most=100, playlist_id=playlist_id)

    def playlist_add_items(self, playlist_id, items, position=None):
        with self._lock:
            playlist = self._mine(playlist_id)
            at = len(playlist["entries"]) if position is None else position
            if not 0 <= at <= len(playlist["entries"]):
                raise _error(400, "Index out of bounds")
            playlist["entries"][at:at] = self._entries_for(items)
            return self._changed(playlist)

    def playlist_remove_all_occurrences_of_items(self, playlist_id, items, snapshot_id=None):
        with self._lock:
            _check_size(items, 100)
            playlist = self._mine(playlist_id)
            playlist["entries"] = [e for e in playlist["entries"] if e["track"]["uri"] not in items]
            return self._changed(playlist)

    def playlist_replace_items(self, playlist_id, items):
        with self._lock:
            playlist = self._mine(playlist_id)
            playlist["entries"] = self._entries_for(items)
            return self._changed(playlist)

    def playlist_reorder_items(self, playlist_id, range_start, insert_before, range_length=1, snapshot_id=None):
        with self._lock:
            playlist = self._mine(playlist_id)
            entries = playlist["entries"]
            if not 0 <= range_start < len(entries) or not 0 <= insert_before <= len(entries):
                raise _error(400, "Index out of bounds")
            moving = entries[range_start : range_start + range_length]
            rest = entries[:range_start] + entries[range_start + range_length :]
            at = insert_before - len(moving) if insert_before > range_start else insert_before
            playlist["entries"] = rest[:at] + moving + rest[at:]
            return self._changed(playlist)

    def current_user_playlist_create(self, name, public=True, collaborative=False, description=""):
        with self._lock:
            return self._describe(self._library.add_playlist(name, [], description=description, public=public))

    def user_playlist_create(self, user, name, public=True, collaborative=False, description=""):
        return self.current_user_playlist_create(name, public, collaborative, description)

    # --- Liked Songs ---

    def current_user_saved_tracks(self, limit=20, offset=0, market=None):
        return self._page("current_user_saved_tracks", self._library.liked, limit, offset)

    def current_user_saved_tracks_add(self, tracks=None):
        with self._lock:
            adding = self._entries_for(tracks or [])
            uris = {e["track"]["uri"] for e in adding}
            self._library.liked = adding + [e for e in self._library.liked if e["track"]["uri"] not in uris]

    def current_user_saved_tracks_delete(self, tracks=None):
        with self._lock:
            ids = {_last_part(t) for t in tracks or []}
            self._library.liked = [e for e in self._library.liked if e["track"]["id"] not in ids]

    # --- Playback ---

    def _progress(self) -> int:
        """Where the song is, moving on to the next if it has ended."""
        while True:
            playing = self.play == "playing"
            at = self._at_ms + (int((time.time() - self._since) * 1000) if playing else 0)
            length = self._queue[self._position]["duration_ms"]
            if not playing or at < length:
                return min(at, length)
            ended = self._since + (length - self._at_ms) / 1000
            self._library.plays.append((int(ended - length / 1000), self._queue[self._position]))
            self._position = (self._position + 1) % len(self._queue)
            self._at_ms, self._since = 0, ended

    def _go(self, position: int, at_ms: int = 0) -> None:
        self._position = position % len(self._queue)
        self._at_ms, self._since = at_ms, time.time()

    def _need_device(self) -> None:
        if self.play not in ("playing", "paused"):
            raise _error(404, "Player command failed: No active device found", reason="NO_ACTIVE_DEVICE")

    def show(self, track: dict) -> None:
        """Puts a song on, for the controls page."""
        with self._lock:
            self._queue = [track, *(t for t in self._queue if t["uri"] != track["uri"])]
            self._go(0, min(60_000, track["duration_ms"] // 2))

    def set_play(self, play: str) -> None:
        with self._lock:
            self._at_ms, self._since = self._progress(), time.time()
            self.play = play

    def finish_song(self) -> None:
        """Plays the song to its end, so it counts as a play."""
        with self._lock:
            self.set_play("playing")
            left = self._queue[self._position]["duration_ms"] - self._at_ms
            self._since -= (left + 1) / 1000
            self._progress()

    def current_playback(self, market=None, additional_types=None):
        with self._lock:
            device = {"id": "demodevice", "name": "Test Speaker", "type": "Speaker", "is_active": True}
            if self.play in ("last", "nothing"):
                return None
            if self.play == "advert":
                return {"is_playing": True, "item": None, "currently_playing_type": "ad", "progress_ms": 4000, "device": device}
            if self.play == "podcast":
                show = {"name": "The Made-Up Podcast", "images": self._library._images("podcast")}
                episode = {
                    "id": "demoepisode", "uri": "spotify:episode:demoepisode", "type": "episode", "name": "Episode 12: Testing, Testing",
                    "duration_ms": 2_700_000, "images": show["images"], "show": show,
                }
                return {"is_playing": True, "item": episode, "currently_playing_type": "episode", "progress_ms": 600_000, "device": device}
            progress = self._progress()
            return {
                "is_playing": self.play == "playing", "item": self._queue[self._position],
                "currently_playing_type": "track", "progress_ms": progress, "device": device,
            }

    def current_user_recently_played(self, limit=50, after=None, before=None):
        plays = [] if self.play == "nothing" else self._library.plays[-limit:][::-1]
        return {"items": [{"track": t, "played_at": _iso(at), "context": None} for at, t in plays], "next": None}

    def start_playback(self, device_id=None, context_uri=None, uris=None, offset=None, position_ms=None):
        with self._lock:
            self._need_device()
            if uris:
                self._queue = [self.track(uri) for uri in uris]
                self._go(0, position_ms or 0)
            self.set_play("playing")

    def pause_playback(self, device_id=None):
        with self._lock:
            self._need_device()
            self.set_play("paused")

    def next_track(self, device_id=None):
        with self._lock:
            self._need_device()
            self._go(self._position + 1)
            self.play = "playing"

    def previous_track(self, device_id=None):
        with self._lock:
            self._need_device()
            self._go(self._position - 1)
            self.play = "playing"


class Connection:
    """What the app is given: the fake Spotify, with its connection in
    whatever state the controls page has put it."""

    def __init__(self, spotify: FakeSpotify):
        self._spotify = spotify
        self.state = "ok"  # one of controls.CONNECTION

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        call = getattr(self._spotify, name, None)
        if call is None:
            raise NotImplementedError(f"The test server's Spotify has no {name}() yet. Add it to demo/fake_spotify.py.")

        def connected(*args, **kwargs):
            if self.state == "slow":
                time.sleep(1.5)
            elif self.state == "failing":
                raise _error(503, "Service unavailable")
            elif self.state == "rate_limited":
                raise _error(429, "Too many requests", headers={"Retry-After": "3600"})
            return call(*args, **kwargs)

        return connected
