"""Checks on the test setup itself (see conftest.py)."""

from __future__ import annotations

import importlib
import pkgutil
import threading
from pathlib import Path

import pytest
import requests

import core.settings_store as settings_store
import lastfm.scrobble_history as scrobble_history
from conftest import make_track
from playlists.playlist_cache import track_dict

REPO = Path(__file__).resolve().parent.parent
PACKAGES = sorted(path.parent.name for path in REPO.glob("*/__init__.py"))


def _app_modules():
    for package in PACKAGES:
        for info in pkgutil.iter_modules([str(REPO / package)]):
            yield importlib.import_module(f"{package}.{info.name}")


def test_every_data_file_is_in_the_temporary_folder(data_dir):
    outside = []
    checked = 0
    for module in _app_modules():
        for name, value in vars(module).items():
            # spotify_client keeps its path as a string.
            if not isinstance(value, Path) and name != "CACHE_PATH":
                continue
            path = Path(value).resolve()
            if REPO / "static" in path.parents or path == REPO / "static":
                continue  # part of the app, not data
            checked += 1
            if path != data_dir and data_dir not in path.parents:
                outside.append(f"{module.__name__}.{name}")
    assert outside == []
    assert checked > 20


# Run twice: whichever goes second would see the first one's files.
@pytest.mark.parametrize("attempt", [1, 2])
def test_each_test_starts_with_no_data(attempt, data_dir):
    assert list(data_dir.iterdir()) == []
    assert settings_store.get("cascade_auto_hour") is None
    settings_store.put("cascade_auto_hour", 9)
    assert settings_store.get("cascade_auto_hour") == 9


@pytest.mark.parametrize("attempt", [1, 2])
def test_each_test_gets_a_new_scrobble_database(attempt):
    conn = scrobble_history._connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM scrobbles").fetchone()[0] == 0
        with scrobble_history._transaction(conn):
            conn.execute("INSERT INTO artists (name) VALUES ('Artist')")
    finally:
        conn.close()


def test_the_network_is_blocked():
    with pytest.raises(RuntimeError, match="can't use the network"):
        requests.get("https://api.spotify.com/v1/me", timeout=5)


def test_importing_the_app_starts_no_schedulers():
    importlib.import_module("app")
    running = [t for t in threading.enumerate() if getattr(getattr(t, "_target", None), "__name__", "") == "_scheduler_loop"]
    assert running == []


def test_make_track_has_the_fields_the_playlist_cache_stores():
    spotify_track = {"uri": "spotify:track:1", "name": "Song", "artists": [{"id": "1", "name": "Artist"}], "album": {}}
    assert set(make_track()) == set(track_dict(spotify_track, None))


def test_make_track_overrides():
    track = make_track("Dreams", artists="A, B", duration_ms=1)
    assert (track["uri"], track["artist_names"], track["duration_ms"]) == ("spotify:track:Dreams", ["A", "B"], 1)
    with pytest.raises(TypeError, match="durations"):
        make_track(durations=1)
