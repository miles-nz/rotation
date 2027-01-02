"""Every address in the app: that it's only for the owner, and that pages
open, or go back to their tool, when there's nothing to show yet.

These go through the app's own list of addresses, so new ones are included."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from flask import url_for

import app as app_module
from conftest import replace_in_routes
from web.navigation import tool_url

PUBLIC = {"login.login", "login.callback", "login.logout", "static"}
RULES = sorted(app_module.app.url_map.iter_rules(), key=lambda rule: rule.rule)
NOW = int(time.time())


def _address(rule) -> str:
    with app_module.app.test_request_context():
        return url_for(rule.endpoint, **{name: "x" for name in rule.arguments})


def test_every_link_is_to_an_address_that_exists():
    """Including those that only show in states the other tests don't reach."""
    endpoints = {rule.endpoint for rule in RULES}
    root = Path(app_module.app.root_path)
    # url_for, and what passes a name on to it.
    given = re.compile(r"""(?:url_for\(|results_gone\(|pager\(|tool\(|name_link\(|options\(|open\(|back=|_endpoint": )\s*["']([\w.]+)["']""")
    found = [
        (path.name, name) for path in [*root.glob("templates/*.html"), *root.glob("routes/*.py"), *root.glob("web/*.py")]
        for name in given.findall(path.read_text())
    ]
    assert len(found) > 300
    assert [(file, name) for file, name in found if name not in endpoints] == []


# --- Logging in ---


@pytest.mark.parametrize("user_id", [None, "someone-else"])
def test_only_the_owner_gets_in(demo_app, monkeypatch, user_id):
    with demo_app.browser.session_transaction() as session:
        session.clear()
    if user_id:
        demo_app.log_in(user_id)
    reached = []
    for endpoint in app_module.app.view_functions:
        monkeypatch.setitem(app_module.app.view_functions, endpoint, lambda endpoint=endpoint, **_: reached.append(endpoint) or "")

    for rule in RULES:
        if rule.endpoint in PUBLIC:
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            response = demo_app.browser.open(_address(rule), method=method)
            what = f"{method} {rule.rule}"
            if rule.endpoint == "home.page":
                assert response.status_code == 200 and 'href="/login"' in response.text
            elif method == "GET" and not rule.rule.startswith("/api/"):
                assert (response.status_code, response.location) == (302, "/"), what
            else:
                assert response.status_code == 401, what
    assert reached == []


# --- Pages ---

PAGES = [
    rule.rule for rule in RULES
    if "GET" in rule.methods and not rule.arguments and rule.endpoint not in PUBLIC and not rule.rule.startswith("/api/")
]


@pytest.mark.parametrize("path", PAGES)
def test_pages_open_with_nothing_saved(demo_app, path):
    response = demo_app.browser.get(path, follow_redirects=True)
    assert response.status_code == 200
    assert response.request.path == path or response.request.path in PAGES


@pytest.mark.parametrize("path", PAGES)
def test_pages_open_before_anything_is_set_up(path):
    assert app_module.app.test_client().get(path, follow_redirects=True).status_code == 200


def test_logging_out_asks_first(demo_app):
    page = demo_app.browser.get("/settings").text
    before, modal = page.split('<dialog class="modal" id="log-out"')
    modal, after = modal.split("</dialog>", 1)
    assert 'data-modal="log-out"' in before
    assert 'href="/logout"' in modal and "data-close" in modal
    assert "/logout" not in before + after


def test_every_modal_opened_is_on_its_page():
    """A row in a partial (_name.html) uses the modal of the page that includes it."""
    templates = {path.name: path.read_text() for path in (Path(app_module.app.root_path) / "templates").glob("*.html")}
    for name, text in templates.items():
        pages = [name] if not name.startswith("_") else [page for page, other in templates.items() if f'"{name}"' in other]
        for modal in re.findall(r'data-modal="([\w-]+)"', text):
            assert pages and all(f'modal("{modal}"' in templates[page] for page in pages), f"{name}: {modal}"
        assert "confirm(" not in text, f"{name} uses the browser's own confirm box"


# --- The back button. static/back.js takes it from here. ---


def _page_kind(page: str) -> str:
    return re.search(r'<body[^>]* data-kind="(\w+)">', page)[1]


def _back_link(page: str) -> str:
    links = re.findall(r'<a class="round-button" href="([^"]+)" data-back title="Back">', page)
    assert len(links) == 1
    return links[0]


@pytest.mark.parametrize("path", [path for path in PAGES if path != "/"])
def test_every_page_but_the_homepage_has_a_back_button(demo_app, path):
    response = demo_app.browser.get(path, follow_redirects=True)
    if response.request.path == "/":
        assert "data-back" not in response.text
    if response.request.path == "/" or response.mimetype != "text/html" or "<body" not in response.text:
        return  # or it isn't a page
    back = _back_link(response.text)
    assert back != response.request.path
    assert demo_app.browser.get(back).status_code == 200


def test_a_scan_and_its_results_go_back_to_the_tool(demo_app):
    ids = [demo_app.id(name) for name in list(demo_app.playlists())[:2]]
    progress = demo_app.get("/duplicates/scan", {"playlist_id": ids})
    results = demo_app.finish(progress)
    assert (_page_kind(progress.text), _back_link(progress.text)) == ("passing", "/duplicates")
    assert (_page_kind(results), _back_link(results)) == ("results", "/duplicates")
    done = demo_app.post("/duplicates/remove")
    assert (done.status_code, _page_kind(done.text), _back_link(done.text)) == (200, "done", "/duplicates")


def test_every_page_says_what_kind_it_is():
    """Results, Done and progress pages have to, or the back button would go to them."""
    kinds = {"_result": "results", "_done": "done", "_applied": "done", "progress": "passing", "_busy": "passing"}
    templates = Path(app_module.app.root_path) / "templates"
    # These only ever answer a form, which makes them done.
    by_post = {name for name in (path.stem for path in templates.glob("*_done.html"))} - {
        "cascade_done", "playlist_reorder_done", "snapshots_run_done"}
    for path in templates.glob("*.html"):
        for ending, kind in kinds.items():
            if path.stem.endswith(ending) and path.stem not in by_post:
                assert f"{{% block page_kind %}}{kind}{{% endblock %}}" in path.read_text(), path.name


@pytest.mark.parametrize("path, back", [
    ("/listen-through/songs", "/listen-through"),
    ("/listen-through/list/x", "/listen-through"),
    ("/listening-visuals/river", "/"),
    ("/snapshots/a/b/compare", "/snapshots"),
    ("/jobs/cascade", "/"),
    ("/duplicates", "/"),
])
def test_where_back_goes_when_a_page_was_opened_directly(path, back):
    with app_module.app.test_request_context(path):
        assert tool_url() == back


# --- Results, before there are any ---

RESULTS = {
    "/liked-songs-sync/diff/result": "/liked-songs-sync",
    "/duplicates/scan/result": "/duplicates",
    "/playlist-filter/scan/result": "/playlist-filter",
    "/playlist-cleanup/scan/result": "/playlist-cleanup",
    "/playlist-diff/scan/result": "/playlist-diff",
    "/playlist-search/scan/result": "/playlist-search",
    "/album-swap/scan/result": "/album-swap",
    "/scrobble-fixes/job/result": "/scrobble-fixes",
    "/listen-through/job/result": "/listen-through",
    "/most-played/scan/result": "/most-played",
    "/forgotten-favourites/scan/result": "/forgotten-favourites",
    "/find-more/scan/result": "/find-more",
    "/old-songs/scan/result": "/old-songs",
    "/ranking-check/scan/result": "/ranking-check",
    "/playlist-overlap/scan/result": "/playlist-overlap",
    "/listening-visuals/shape": "/listening-visuals",
    "/listening-visuals/river": "/listening-visuals",
    "/listening-visuals/month": "/listening-visuals",
    "/playlist-prepend/scan/result": "/playlist-prepend",
    "/playlist-reorder/scan/result": "/playlist-reorder",
    "/playlist-reorder/apply/result": "/playlist-reorder",
    "/snapshots/run/result": "/snapshots",
    "/snapshots/applied": "/snapshots",
    "/cascade/step": "/cascade",
    "/cascade/done": "/cascade",
}


def test_every_result_page_is_listed():
    assert {path for path in PAGES if path.endswith("/result")} <= set(RESULTS)


@pytest.mark.parametrize("path, tool", RESULTS.items())
def test_a_result_page_with_no_result_goes_back(demo_app, path, tool):
    response = demo_app.browser.get(path, follow_redirects=True)
    assert (response.status_code, response.request.path) == (200, tool)


# The forms on them. Restarting the app loses the results, and so does sending one twice.
APPLIES = {
    "/liked-songs-sync/apply": "/liked-songs-sync",
    "/duplicates/remove": "/duplicates",
    "/playlist-filter/apply": "/playlist-filter",
    "/playlist-cleanup/remove": "/playlist-cleanup",
    "/playlist-diff/add": "/playlist-diff",
    "/playlist-search/apply": "/playlist-search",
    "/album-swap/apply": "/album-swap",
    "/most-played/apply": "/most-played",
    "/forgotten-favourites/apply": "/forgotten-favourites",
    "/find-more/apply": "/find-more",
    "/old-songs/apply": "/old-songs",
    "/ranking-check/move": "/ranking-check",
    "/ranking-check/undo": "/ranking-check",
    "/ranking-check/dismiss": "/ranking-check",
    "/playlist-prepend/add": "/playlist-prepend",
    "/playlist-reorder/apply": "/playlist-reorder",
    "/playlist-reorder/reroll": "/playlist-reorder",
    "/cascade/step/apply": "/cascade",
}
GONE = ("Those results have gone", "The Cascade was interrupted")


@pytest.mark.parametrize("path, tool", APPLIES.items())
def test_a_form_whose_results_have_gone_says_so(demo_app, path, tool):
    before = demo_app.playlists()
    response = demo_app.browser.post(path, data={"key": "a", "tier": 0}, follow_redirects=True)
    assert (response.status_code, response.request.path) == (200, tool)
    assert sum(response.text.count(message) for message in GONE) == 1
    assert demo_app.playlists() == before
    assert not any(message in demo_app.browser.get(tool).text for message in GONE)  # only said once


@pytest.mark.parametrize("path, tool", [(path, tool) for path, tool in RESULTS.items() if tool in APPLIES.values() and path not in ("/playlist-reorder/apply/result", "/cascade/done")])
def test_a_result_page_whose_results_have_gone_says_so(demo_app, path, tool):
    page = demo_app.browser.get(path, follow_redirects=True).text
    assert any(message in page for message in GONE)


# --- Scans, with something missing ---

CRITERION = {"field": "release_year", "operator": "is", "value": "2020", "value2": ""}
# What each scan needs, and the page to go back to without it. test_demo.py
# and test_forms.py run them with everything there.
SCANS = {
    "/liked-songs-sync/diff": ("/liked-songs-sync", {"playlist_id_1": "a", "playlist_id_2": "b"}),
    "/duplicates/scan": ("/duplicates", {"playlist_id": ["a", "b"]}),
    "/playlist-filter/scan": ("/playlist-filter", {
        "playlist_id": "a", **CRITERION, "destination_mode": "existing", "destination_playlist_id": "b"}),
    "/playlist-cleanup/scan": ("/playlist-cleanup", {"playlist_id": "a", "field": "added_date", "operator": "before", "value": "2020"}),
    "/playlist-diff/scan": ("/playlist-diff", {"source_id": "a", "target_id": "b"}),
    "/playlist-search/scan": ("/playlist-search", {"playlist_id": "a", **CRITERION}),
    "/album-swap/scan": ("/album-swap", {"album_id": "a", "playlist_id": "b"}),
    "/album-swap/detect": ("/album-swap", {"playlist_id": "a"}),
    "/most-played/scan": ("/most-played", {"entity_type": "track", "count": 5}),
    "/forgotten-favourites/scan": ("/forgotten-favourites", {"min_plays": 5, "months": 5}),
    "/find-more/scan": ("/find-more", {"playlist_id": "a", "mode": "tracks"}),
    "/old-songs/scan": ("/old-songs", {"year": 2020, "count": 5}),
    "/ranking-check/scan": ("/ranking-check", {"tier_id": ["a", "b"], "year_id": "c"}),
    "/playlist-overlap/scan": ("/playlist-overlap", {"main_id": "a", "colour_id": "b"}),
    "/listening-visuals/shape/prepare": ("/listening-visuals", {"from_ts": NOW - 86400, "to_ts": NOW}),
    "/listening-visuals/river/prepare": ("/listening-visuals", {"from_ts": NOW - 86400, "to_ts": NOW}),
    "/listening-visuals/month/prepare": ("/listening-visuals", {"from_ts": NOW - 86400, "to_ts": NOW, "month": "2020-01"}),
    "/playlist-prepend/scan": ("/playlist-prepend", {"source_id": "a", "destination_id": "b"}),
    "/playlist-reorder/scan": ("/playlist-reorder", {"playlist_id": "a", "mode": "sort", "sort_field": "title", "sort_dir": "asc"}),
}
OPTIONAL = {"value2", "destination_mode", "month"}
NEEDS_NOTHING = {"/scrobble-fixes/scan"}


def test_every_scan_is_listed():
    scans = {path for path in PAGES if path.endswith(("/scan", "/diff", "/detect", "/prepare"))}
    assert scans - NEEDS_NOTHING == set(SCANS)


@pytest.fixture
def started(monkeypatch) -> list:
    """The jobs that were asked for, which aren't run."""
    jobs = []
    replace_in_routes(monkeypatch, "start_job", lambda job, target, **page: jobs.append(job) or "started")
    return jobs


@pytest.mark.parametrize("path", SCANS)
def test_a_scan_with_something_missing_goes_back(demo_app, started, path):
    tool, params = SCANS[path]
    assert demo_app.get(path, params).text == "started"
    started.clear()
    for name in params:
        if name in OPTIONAL:
            continue
        response = demo_app.get(path, {k: v for k, v in params.items() if k != name})
        assert (response.status_code, response.location) == (302, tool), f"without {name}"
    assert started == []


@pytest.mark.parametrize("path, params", [
    ("/duplicates/scan", {"playlist_id": "a"}),
    ("/ranking-check/scan", {"tier_id": "a", "year_id": "b"}),
    ("/playlist-prepend/scan", {"source_id": "a", "destination_id": "a"}),
    ("/playlist-overlap/scan", {"main_id": "a", "colour_id": "a"}),
    ("/playlist-filter/scan", {"playlist_id": "a", **CRITERION, "destination_mode": "new"}),
    ("/playlist-search/scan", {"playlist_id": "a", **CRITERION, "value": ""}),
])
def test_a_scan_that_makes_no_sense_goes_back(demo_app, started, path, params):
    assert demo_app.get(path, params).location == SCANS[path][0]
    assert started == []


@pytest.mark.parametrize("steps", ["", "[]", "not json"])
def test_a_cascade_with_no_steps_goes_back(demo_app, started, steps):
    assert demo_app.post("/cascade/start", {"steps": steps}).location == "/cascade"
    assert demo_app.post("/cascade/start-default").location == "/cascade"
    assert started == []


# --- The song that's playing, in the header ---


@pytest.mark.parametrize("path, in_header", [("/", False), ("/menu", True), ("/duplicates", True), ("/settings", True)])
def test_every_page_but_the_homepage_has_the_current_song(demo_app, path, in_header):
    html = demo_app.get(path).text
    assert ('class="current-song-slot"' in html) == in_header
    assert 'data-state-url="/api/now-playing"' in html
    # The homepage has it in the menu, and its own script fills that in.
    assert html.count("/static/current_song.js") == 1
    if path == "/":
        assert html.index("/static/current_song.js") < html.index("/static/now_playing.js")


def test_nothing_asks_for_the_current_song_when_logged_out(demo_app):
    with demo_app.browser.session_transaction() as session:
        session.clear()
    html = demo_app.get("/").text
    assert "current_song.js" not in html and "current-song-slot" not in html
