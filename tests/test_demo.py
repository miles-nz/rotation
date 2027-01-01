"""Checks the test server (demo/) still runs the whole app, by using it over
HTTP like a browser would. It's a separate process, since it replaces parts of
the app that the other tests use."""

from __future__ import annotations

import inspect
import re
import socket
import subprocess
import sys
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path

import pytest
import requests
from spotipy import Spotify

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "demo"))
from fake_spotify import FakeSpotify  # noqa: E402

YEAR = time.localtime().tm_year


@pytest.fixture(autouse=True)
def no_network():
    """These tests have to connect to the test server, so conftest's block is
    off. The server has its own."""


class _Form(HTMLParser):
    """What submitting the page's form with this action would send, with
    every box ticked."""

    def __init__(self, page: str, action: str):
        super().__init__()
        self._action = action
        self._inside = False
        self.fields: list[tuple[str, str]] = []
        self.found = False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._inside = (a.get("action") or "").split("?")[0] == self._action
            self.found = self.found or self._inside
        elif tag == "input" and self._inside and a.get("name") and a.get("type") not in ("radio", "submit", "button"):
            self.fields.append((a["name"], a.get("value") or "on"))

    def handle_endtag(self, tag):
        if tag == "form":
            self._inside = False


class Demo:
    def __init__(self, port: int, process):
        self.url = f"http://127.0.0.1:{port}"
        self.port = port
        self.process = process
        self.session = requests.Session()

    def get(self, path: str, **params) -> requests.Response:
        response = self.session.get(self.url + path, params=params, timeout=30)
        assert response.status_code == 200, f"{path} gave {response.status_code}"
        return response

    def post(self, path: str, data=None) -> requests.Response:
        response = self.session.post(self.url + path, data=data, timeout=30)
        assert response.status_code == 200, f"{path} gave {response.status_code}"
        return response

    def run(self, path: str, **params) -> str:
        """Starts a job, waits for it and returns its result page."""
        return self.finish(self.get(path, **params).text, path)

    def finish(self, progress_page: str, what: str) -> str:
        urls = dict(re.findall(r'const (STATUS|RESULT)_URL = "([^"]+)"', progress_page))
        assert urls, f"{what} didn't start a job"
        for _ in range(300):
            status = self.get(urls["STATUS"]).json()
            if status["status"] not in ("running", "cancelling"):
                break
            time.sleep(0.1)
        assert status["status"] == "done", f"{what}: {status}"
        return self.get(urls["RESULT"]).text

    def submit(self, page: str, action: str, leave_out=lambda name, value: False) -> str:
        form = _Form(page, action)
        assert form.found, f"no form for {action}"
        return self.post(action, [field for field in form.fields if not leave_out(*field)]).text

    def playlists(self) -> dict:
        return {name: p["uris"] for name, p in self.get("/demo/playlists").json().items()}

    def ids(self) -> dict:
        return {name: p["id"] for name, p in self.get("/demo/playlists").json().items()}


def _wait_until_up(demo: Demo) -> None:
    for _ in range(150):
        assert demo.process.poll() is None, "the test server stopped"
        try:
            return demo.get("/demo/state").json()
        except requests.ConnectionError:
            time.sleep(0.2)
    raise AssertionError("the test server didn't start")


@pytest.fixture(scope="module")
def demo():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            [sys.executable, str(REPO / "demo" / "serve.py"), "--no-reload", "--port", str(port)],
            stdout=log, stderr=subprocess.STDOUT, cwd=REPO,
        )
        server = Demo(port, process)
        try:
            _wait_until_up(server)
            yield server
            log.seek(0)
            output = log.read().decode()
            assert "Traceback" not in output, output[output.index("Traceback") :][:4000]
            assert "blocked a connection" not in output
        finally:
            process.terminate()
            process.wait(10)


def _app_source() -> str:
    folders = [p.parent for p in REPO.glob("*/__init__.py")]
    return "\n".join(f.read_text() for folder in folders for f in folder.glob("*.py")) + (REPO / "app.py").read_text()


def test_the_fake_spotify_has_every_call_the_app_makes():
    used = {name for name in re.findall(r"\bsp\.([a-z]\w*)\(", _app_source())}
    assert len(used) > 20
    assert sorted(name for name in used if not hasattr(FakeSpotify, name)) == []


def test_the_fake_spotify_takes_what_spotipy_takes():
    for name, call in vars(FakeSpotify).items():
        if name.startswith("_") or name in ("show", "set_play", "finish_song"):
            continue
        # Only names are compared: a call spotipy would refuse is refused here.
        assert set(inspect.signature(call).parameters) <= set(inspect.signature(getattr(Spotify, name)).parameters), name


def test_every_page_opens(demo):
    source = (REPO / "app.py").read_text()
    pages = [
        path for path, options in re.findall(r'@app\.route\("([^"<]+)"(.*)\)\n', source)
        if ("methods" not in options or "GET" in options) and not path.startswith("/api/") and path != "/logout"
    ]
    assert len(pages) > 50
    for path in pages:
        demo.get(path)
    for path in ("/api/now-playing", "/api/playlists", "/api/search?q=the", "/api/search-albums?q=the", "/demo"):
        demo.get(path)


def test_the_song_page(demo):
    uri = demo.get("/demo/set", cover="white", play="playing").json()["uri"]
    track = demo.get("/api/now-playing").json()["track"]
    assert track["uri"] == uri
    assert requests.get(track["image_url"], timeout=5).headers["Content-Type"] == "image/png"
    song = demo.get("/api/now-playing/song", uri=uri).json()
    assert song["plays"] and song["ranking"]["tiers"]
    assert demo.get("/api/now-playing/tags", uri=uri).json()["tags"]
    demo.post("/now-playing/control", {"action": "next"})
    assert demo.get("/api/now-playing").json()["track"]["uri"] != uri


@pytest.mark.parametrize(
    "play, status",
    [("paused", "paused"), ("last", "last"), ("nothing", "none"), ("advert", "unknown"), ("podcast", "playing"), ("playing", "playing")],
)
def test_playback_states(demo, play, status):
    demo.get("/demo/set", play=play)
    assert demo.get("/api/now-playing").json()["status"] == status


def test_notifications(demo):
    kinds = ["snapshot_failed", "cascade_failed", "cascade_review", "scrobble_fixes"]
    assert sorted(demo.get("/demo/set", notify=kinds).json()["notify"]) == sorted(kinds)
    demo.get("/notifications")
    demo.get("/cascade/resume-auto")
    assert demo.get("/demo/set", notify="").json()["notify"] == []


def test_spotify_going_wrong(demo):
    try:
        demo.get("/demo/set", spotify="rate_limited")
        assert demo.session.get(demo.url + "/api/playlists", timeout=30).status_code == 429
    finally:
        demo.get("/demo/set", spotify="ok")
    demo.get("/api/playlists")


def test_logging_out_and_in(demo):
    browser = Demo(demo.port, demo.process)
    browser.get("/logout")
    assert browser.session.get(demo.url + "/api/playlists", timeout=30).status_code == 401
    browser.get("/login")
    browser.get("/api/playlists")
    # The real app's cookie, on another port of the same address, is left alone.
    assert "session" not in browser.session.cookies.keys()


def test_duplicate_finder(demo):
    ids, before = demo.ids(), demo.playlists()
    shared = set(before["Running"]) & set(before["Late Night"])
    assert shared
    page = demo.run("/duplicates/scan", playlist_id=[ids["Running"], ids["Late Night"]])
    # A tick means keep: untick the copies in Running.
    demo.submit(
        page, "/duplicates/remove",
        leave_out=lambda name, value: name == "not_duplicate" or name == "keep" and value.startswith(ids["Running"]),
    )
    after = demo.playlists()
    assert not shared & set(after["Running"]) & set(after["Late Night"])
    assert after["Everything"] == before["Everything"]


def test_prepend(demo):
    ids, before = demo.ids(), demo.playlists()
    page = demo.run("/playlist-prepend/scan", source_id=ids["New Finds"], destination_id=ids["Late Night"])
    demo.submit(page, "/playlist-prepend/add")
    new = [uri for uri in before["New Finds"] if uri not in before["Late Night"]]
    assert set(demo.playlists()["Late Night"][: len(new)]) == set(new)


def test_snapshot_and_rollback(demo):
    demo.finish(demo.post("/snapshots/run").text, "taking snapshots")
    ids, before = demo.ids(), demo.playlists()
    listing = demo.get("/snapshots").text
    snapshots = re.findall(rf"/snapshots/{ids['Running']}/(\w+)", listing)
    assert snapshots
    path = f"/snapshots/{ids['Running']}/{min(snapshots)}"
    demo.run(path + "/compare")
    demo.finish(demo.submit(demo.get(path + "/rollback").text, path + "/rollback"), "rollback")
    assert demo.playlists()["Running"] != before["Running"]


@pytest.mark.parametrize(
    "path, params",
    [
        ("/liked-songs-sync/diff", lambda ids: {"playlist_id_1": ids["Everything"], "playlist_id_2": ids[str(YEAR)]}),
        ("/playlist-filter/scan", lambda ids: {
            "playlist_id": ids["Everything"], "field": "release_year", "operator": "is", "value": YEAR - 1, "value2": "",
            "destination_mode": "existing", "destination_playlist_id": ids["Running"], "destination_playlist_name": "Running"}),
        ("/playlist-cleanup/scan", lambda ids: {
            "playlist_id": ids["Running"], "field": "added_date", "operator": "older_than", "value": 1, "value2": "weeks"}),
        ("/playlist-diff/scan", lambda ids: {"source_id": ids["Running"], "target_id": ids["Everything"]}),
        ("/playlist-search/scan", lambda ids: {
            "playlist_id": ids["Everything"], "field": "release_year", "operator": "is", "value": YEAR - 1, "value2": ""}),
        ("/playlist-reorder/scan", lambda ids: {"playlist_id": ids["Everything"], "mode": "sort", "sort_field": "title", "sort_dir": "asc"}),
        ("/playlist-overlap/scan", lambda ids: {"main_id": ids["Everything"], "colour_id": [ids["Running"], ids["Late Night"]]}),
        ("/album-swap/scan", lambda ids: {"playlist_id": ids["Everything"], "album_id": "demoalbum0000000000001"}),
        ("/album-swap/detect", lambda ids: {"playlist_id": ids["Everything"], "window": "all"}),
        ("/most-played/scan", lambda ids: {"entity_type": "track", "period": "overall", "count": 20}),
        ("/most-played/scan", lambda ids: {"entity_type": "album", "period": "12month", "count": 20}),
        ("/most-played/scan", lambda ids: {"entity_type": "artist", "period": "overall", "count": 20}),
        ("/forgotten-favourites/scan", lambda ids: {"min_plays": 10, "months": 12}),
        ("/find-more/scan", lambda ids: {"playlist_id": ids["Late Night"], "mode": "tracks"}),
        ("/old-songs/scan", lambda ids: {"year": YEAR - 1, "count": 20, "min_plays": 3}),
        ("/ranking-check/scan", lambda ids: {
            "tier_id": [i for name, i in ids.items() if name.startswith("Tier")], "year_id": ids[str(YEAR - 1)]}),
        ("/scrobble-fixes/scan", lambda ids: {}),
        ("/listening-visuals/shape/prepare", lambda ids: {"from_ts": int(time.time()) - 30 * 86400, "to_ts": int(time.time())}),
        ("/listening-visuals/river/prepare", lambda ids: {"from_ts": 0, "to_ts": int(time.time())}),
        ("/listening-visuals/month/prepare", lambda ids: {"from_ts": int(time.time()) - 40 * 86400, "to_ts": int(time.time()) - 10 * 86400, "month": f"{YEAR - 1}-12"}),
    ],
)
def test_other_scans(demo, path, params):
    demo.run(path, **params(demo.ids()))


def test_listen_through(demo):
    ids = demo.ids()
    demo.post("/listen-through/sources", {"playlist_id": [ids["Everything"], ids["Road Trip"]]})
    demo.run("/listen-through/build")
    demo.run("/listen-through/swaps/find")
    demo.run("/listen-through/transitions/find")
    demo.post("/listen-through/start")  # without ticking the box to confirm
    assert len(demo.playlists()) == len(ids)
    demo.finish(demo.post("/listen-through/start", {"confirm": "1"}).text, "starting a listen-through")
    assert len(demo.playlists()) == len(ids) + 1


def test_reorder(demo):
    ids, before = demo.ids(), demo.playlists()
    page = demo.run("/playlist-reorder/scan", playlist_id=ids["Everything"], mode="sort", sort_field="title", sort_dir="asc")
    assert "/playlist-reorder/apply" in page
    demo.finish(demo.post("/playlist-reorder/apply", {"destination": "in_place"}).text, "reorder")
    after = demo.playlists()["Everything"]
    assert after != before["Everything"] and sorted(after) == sorted(before["Everything"])


def test_album_swap(demo):
    before = demo.playlists()
    page = demo.run("/album-swap/detect", playlist_id=demo.ids()["Everything"], window="all")
    swaps = re.findall(r'name="swap_id"[^>]*value="([^"]+)"', page)
    assert swaps
    demo.post("/album-swap/apply", {"swap_id": swaps})
    assert demo.playlists()["Everything"] != before["Everything"]


def test_ranking_a_song(demo):
    before = demo.playlists()
    ids = demo.ids()
    uri = next(u for u in before["Everything"] if not any(u in before[n] for n in before if n.startswith("Tier")))
    demo.get("/demo/set", song=uri, play="playing")
    demo.get("/api/now-playing")
    demo.get("/api/now-playing/song", uri=uri)
    demo.post("/now-playing/rank", {"uri": uri, "tier_id": ids["Tier 1 - Best"]})
    assert uri in demo.playlists()["Tier 1 - Best"]


def test_cascade(demo):
    page = demo.post("/cascade/start-default").text
    page = demo.finish(page, "cascade")
    for _ in range(3):
        page = demo.submit(page, "/cascade/step/apply")
    demo.get("/cascade/done")
    # Its last step makes Liked Songs match two playlists.
    after = demo.playlists()
    assert set(after["Liked Songs"]) == set(after["Everything"]) | set(after[str(YEAR)])


def test_it_keeps_to_its_own_files(demo):
    import serve

    folder = serve.data_dir(demo.port)
    assert (folder / "settings.json").exists() and (folder / ".lastfm_cache" / "scrobbles.sqlite3").exists()


def test_the_outside_world_is_blocked():
    code = (
        "import sys; sys.path[:0] = ['demo', '.']; import serve, requests; serve._block_network(1)\n"
        "for url in ('https://api.spotify.com/v1/me', 'http://127.0.0.1:8888/'):\n"
        "    try: requests.get(url, timeout=3)\n"
        "    except requests.ConnectionError: print('blocked')"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=60)
    assert result.stdout.split() == ["blocked", "blocked"], result.stderr


# Last: it starts the server again.
def test_reset(demo):
    first = demo.get("/demo/state").json()["started"]
    changed = demo.playlists()
    demo.post("/demo/reset")
    for _ in range(100):
        time.sleep(0.2)
        try:
            if demo.get("/demo/state").json()["started"] != first:
                break
        except requests.ConnectionError:
            pass
    else:
        raise AssertionError("it didn't start again")
    assert len(demo.playlists()) < len(changed)
