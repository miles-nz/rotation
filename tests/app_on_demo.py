"""The app on the test server's made-up music (demo/), inside the test, for
tests that need a fresh library each time or to change how the app is set up.
test_demo.py uses the test server itself."""

from __future__ import annotations

import pickle
import re
import sys
import time
from functools import lru_cache
from pathlib import Path

import pytest
from werkzeug.datastructures import MultiDict

import app as app_module
import routes.cascade as cascade_routes
import core.cascade_scheduler as cascade_scheduler
import core.snapshot_scheduler as snapshot_scheduler
import lastfm.lastfm_client as lastfm_client
import lastfm.scrobble_fixes as scrobble_fixes
import lastfm.scrobble_history as scrobble_history
import listen_through.swaps as swaps
import listen_through.transitions as transitions
import listenbrainz.listenbrainz_client as listenbrainz_client
import spotify.now_playing as now_playing
from web.jobs import JOBS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demo"))
from fake_lastfm import FakeLastfm  # noqa: E402
from fake_spotify import FakeSpotify  # noqa: E402
from library import ME, Library  # noqa: E402


class AppOnDemo:
    def __init__(self, library: Library, spotify: FakeSpotify):
        self.library = library
        self.spotify = spotify
        self.browser = app_module.app.test_client()

    def log_in(self, user_id: str = ME) -> None:
        with self.browser.session_transaction() as session:
            session["user_id"] = user_id

    def get(self, path: str, params: dict | None = None):
        return self.browser.get(path, query_string=MultiDict(params or {}))

    def post(self, path: str, form: dict | None = None):
        return self.browser.post(path, data=MultiDict(form or {}))

    def scan(self, path: str, params: dict | None = None) -> str:
        """Starts a job, waits for it and returns its result page."""
        return self.finish(self.get(path, params))

    def finish(self, progress) -> str:
        assert progress.status_code == 200, progress.headers.get("Location")
        urls = dict(re.findall(r'const (STATUS|RESULT)_URL = "([^"]+)"', progress.text))
        assert urls, "no job was started"
        deadline = time.monotonic() + 20
        while (status := self.get(urls["STATUS"]).json)["status"] in ("running", "cancelling"):
            assert time.monotonic() < deadline, "the job never finished"
            time.sleep(0.005)
        assert status["status"] == "done", status
        page = self.get(urls["RESULT"])
        assert page.status_code == 200, page.headers.get("Location")
        return page.text

    def id(self, name: str) -> str:
        return self.library.playlist_named(name)["id"]

    def playlists(self) -> dict[str, list[str]]:
        """What's in every playlist, and in Liked Songs."""
        found = {p["name"]: [e["track"]["uri"] for e in p["entries"]] for p in self.library.playlists.values()}
        return {**found, "Liked Songs": [e["track"]["uri"] for e in self.library.liked]}


@lru_cache(maxsize=None)
def _made_library() -> bytes:
    """Unpickling a library is several times quicker than making one."""
    return pickle.dumps(Library("http://127.0.0.1:1", time.time()))


@pytest.fixture
def demo_app(monkeypatch):
    """The app with Spotify and Last.fm set up, logged in, and nothing saved."""
    from conftest import set_up_spotify  # conftest.py imports this file

    library = pickle.loads(_made_library())
    spotify, lastfm = FakeSpotify(library), FakeLastfm(library)
    for name in ("LASTFM_API_KEY", "LASTFM_USERNAME"):
        monkeypatch.setenv(name, "demo")
    monkeypatch.setenv("SPOTIFY_OWNER_ID", ME)
    set_up_spotify(monkeypatch, spotify)
    for module in (cascade_scheduler, snapshot_scheduler):
        monkeypatch.setattr(module, "get_authenticated_client", lambda *args, **kwargs: spotify)
    monkeypatch.setattr(lastfm_client, "_get", lastfm.fake_get)
    monkeypatch.setattr(listenbrainz_client, "get_similar_artists", lastfm.listenbrainz_similar)
    # There's no one to be polite to.
    monkeypatch.setattr(scrobble_history, "_REQUEST_DELAY_SECONDS", 0)
    monkeypatch.setattr(scrobble_fixes, "SPOTIFY_CALL_INTERVAL", 0)
    monkeypatch.setattr(swaps, "SEARCH_INTERVAL", 0)
    monkeypatch.setattr(transitions, "ALBUM_TRACKS_INTERVAL", 0)
    monkeypatch.setattr(now_playing, "_last_played", None)
    monkeypatch.setattr(cascade_routes, "_cascade_run", None)
    for job in JOBS.values():
        # Also puts them back afterwards, so later tests find jobs that haven't run.
        monkeypatch.setattr(job, "result", None)
        monkeypatch.setattr(job, "page", None)
        monkeypatch.setitem(job._state, "status", "idle")

    demo = AppOnDemo(library, spotify)
    demo.log_in()
    yield demo
    deadline = time.monotonic() + 20
    while any(job.status()["status"] in ("running", "cancelling") for job in JOBS.values()):
        assert time.monotonic() < deadline, "a job never finished"
        time.sleep(0.005)
