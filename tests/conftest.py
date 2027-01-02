from __future__ import annotations

import atexit
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

import dotenv
import pytest

# Everything down to "App modules" has to happen before any of the app's
# modules are imported: they work out their data file paths, and load .env,
# as they're imported.

# Every data file lives under DATA_DIR (core/paths.py), so this one setting
# moves them all out of the way of the real ones.
_DATA_DIR = Path(tempfile.mkdtemp(prefix="rotation-tests-")).resolve()
atexit.register(shutil.rmtree, _DATA_DIR, ignore_errors=True)
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = str(_DATA_DIR)

# Tests mustn't depend on (or be able to use) your own settings and API keys.
dotenv.load_dotenv = lambda *args, **kwargs: False
for _name in list(os.environ):
    if _name.startswith(("SPOTIFY_", "LASTFM_", "CASCADE_", "SNAPSHOT_")):
        del os.environ[_name]

# App modules
import core.cascade_scheduler as cascade_scheduler  # noqa: E402
import core.listen_through_scheduler as listen_through_scheduler  # noqa: E402
import core.snapshot_scheduler as snapshot_scheduler  # noqa: E402
import lastfm.scrobble_history as scrobble_history  # noqa: E402
import listen_through.run as listen_through_run  # noqa: E402
import listen_through.songs as listen_through_songs  # noqa: E402
import playlists.song_details as song_details  # noqa: E402
from core.paths import DATA_DIR  # noqa: E402

if DATA_DIR != _DATA_DIR:
    raise RuntimeError("core.paths was imported before the tests' data folder was set")

_start_cascade_scheduler = cascade_scheduler.start_scheduler

# app.py starts these as it's imported, and they'd run alongside the tests.
for _scheduler in (cascade_scheduler, listen_through_scheduler, snapshot_scheduler):
    _scheduler.start_scheduler = lambda *args, **kwargs: None

# The demo_app fixture. It imports app.py, so it comes after that.
from app_on_demo import demo_app  # noqa: E402,F401


@pytest.fixture(autouse=True)
def data_dir(monkeypatch) -> Path:
    """An empty data folder for each test, with nothing remembered in memory
    from the files that were in it."""
    for path in _DATA_DIR.iterdir():
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()

    # Otherwise a new scrobble database never gets its tables.
    monkeypatch.setattr(scrobble_history, "_migrated", False)
    monkeypatch.setattr(listen_through_run, "_first_cache", None)
    monkeypatch.setattr(listen_through_songs, "_pool_cache", None)
    monkeypatch.setattr(listen_through_songs, "_view_cache", {})
    monkeypatch.setattr(song_details, "_songs", {})
    monkeypatch.setattr(song_details, "_progress_cache", None)
    monkeypatch.setattr(song_details, "_play_counts", None)
    return _DATA_DIR


@pytest.fixture
def real_start_scheduler():
    """The daily Cascade scan's start_scheduler, which is switched off above."""
    return _start_cascade_scheduler


@pytest.fixture(autouse=True)
def no_network(monkeypatch) -> None:
    """Fails any test that tries to reach Spotify, Last.fm or anything else."""

    def blocked(*args, **kwargs):
        raise RuntimeError("tests can't use the network")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


def replace_in_routes(monkeypatch, name: str, value) -> None:
    """Replaces something every file in routes/ and web/ imports by name."""
    found = [m for key, m in list(sys.modules.items()) if key.startswith(("routes.", "web.")) and hasattr(m, name)]
    assert found, f"nothing in routes/ or web/ uses {name}"
    for module in found:
        monkeypatch.setattr(module, name, value)


def set_up_spotify(monkeypatch, client=None) -> None:
    """Spotify's settings filled in and someone logged in. client: what the
    app gets to talk to Spotify with, if the test needs it to do anything."""
    for name in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"):
        monkeypatch.setenv(name, "demo")
    monkeypatch.setenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:1/callback")
    client = client or object()
    replace_in_routes(monkeypatch, "get_authenticated_client", lambda *args, **kwargs: client)


def make_track(name: str = "Song", **fields) -> dict:
    """A track as the playlist cache stores it (playlist_cache.track_dict).
    Pass only the fields a test cares about. The uri comes from the name
    unless it's given, so differently named tracks are different songs."""
    track = {
        "uri": f"spotify:track:{name}",
        "name": name,
        "artists": "Artist",
        "artist_id": "artist-id",
        "album": "Album",
        "album_id": None,
        "album_type": "album",
        "album_total_tracks": 10,
        "disc_number": 1,
        "track_number": 1,
        "is_local": False,
        "explicit": False,
        "popularity": 50,
        "duration_ms": 200_000,
        "release_year": 2020,
        "release_date": "2020-01-01",
        "added_at": "2024-01-01T00:00:00Z",
    }
    # Only there once playlist_filter.attach_genres has looked them up.
    unknown = set(fields) - set(track) - {"artist_names", "genres"}
    if unknown:
        raise TypeError(f"not a track field: {', '.join(sorted(unknown))}")
    track.update(fields)
    track.setdefault("artist_names", track["artists"].split(", "))
    return track
