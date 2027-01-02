"""The forms that change playlists: each only changes what was both in the
scan's result and ticked, and nothing when nothing was ticked.

Each test runs the real scan on made-up music, sends the form, and compares
every playlist before and after."""

from __future__ import annotations

import html
import json
import re

import pytest

import app as app_module
import core.settings_store as settings_store
import core.tool_defaults as tool_defaults
import playlists.duplicates as duplicates
import playlists.playlist_cleanup as playlist_cleanup
import playlists.removal_history as removal_history
import playlists.snapshots as snapshots
from library import TIERS
from playlists.playlist_cache import track_dict

CRITERION = {"field": "release_year", "operator": "after", "value": "1900", "value2": ""}


def changed(before: dict, after: dict) -> dict:
    """{playlist: (uris added, uris taken out)} for the playlists that differ."""
    return {
        name: (set(after[name]) - set(before.get(name, [])), set(before.get(name, [])) - set(after[name]))
        for name in after
        if after[name] != before.get(name)
    }


def a_stranger(demo_app, *uris) -> str:
    """A song that's in no playlist, and isn't one of uris."""
    used = {uri for p in demo_app.playlists().values() for uri in p} | set(uris)
    return next(uri for uri in demo_app.library.tracks if uri not in used and "local" not in uri)


# --- Tools that add the ticked songs to a playlist ---

ADDERS = {
    "playlist_search": ("/playlist-search/scan", "/playlist-search/apply", "search"),
    "most_played": ("/most-played/scan", "/most-played/apply", "most-played"),
    "forgotten_favourites": ("/forgotten-favourites/scan", "/forgotten-favourites/apply", "forgotten"),
    "old_songs": ("/old-songs/scan", "/old-songs/apply", "old-songs"),
    "find_more": ("/find-more/scan", "/find-more/apply", "find-more"),
}


def _adder_params(demo_app, tool: str) -> dict:
    return {
        "playlist_search": {"playlist_id": demo_app.id("Running"), **CRITERION},
        "most_played": {"entity_type": "track", "count": 10},
        "forgotten_favourites": {"min_plays": 10, "months": 12},
        "old_songs": {"year": demo_app.library.today.year - 1, "count": 10},
        "find_more": {"playlist_id": demo_app.id("Late Night"), "mode": "tracks"},
    }[tool]


@pytest.fixture(params=ADDERS)
def adder(request, demo_app):
    """(the result's uris, the form's address, the name its ticks have), after
    a scan whose result page shows every one of them."""
    scan, apply, job = ADDERS[request.param]
    page = demo_app.scan(scan, _adder_params(demo_app, request.param))
    result = app_module._JOBS[job].result
    if request.param == "find_more":
        uris, field = [t["uri"] for artist in result["artists"] for t in artist["tracks"]], "add"
    else:
        uris, field = [t["uri"] for t in result["results"]], "track"
    assert len(uris) >= 3 and all(uri in page for uri in uris)
    return uris, apply, field


def test_only_ticked_results_are_added(demo_app, adder):
    uris, apply, field = adder
    before = demo_app.playlists()
    form = {
        field: [uris[0], uris[2], a_stranger(demo_app, *uris)],
        "destination_mode": "existing", "destination_playlist_id": demo_app.id("Empty"), "destination_playlist_name": "Empty",
    }
    assert demo_app.post(apply, form).status_code == 200
    assert changed(before, demo_app.playlists()) == {"Empty": ({uris[0], uris[2]}, set())}

    # Sent again, when the result has been used.
    after = demo_app.playlists()
    assert demo_app.post(apply, form).status_code == 302
    assert demo_app.playlists() == after


def test_ticked_results_can_go_in_a_new_playlist(demo_app, adder):
    uris, apply, field = adder
    before = demo_app.playlists()
    demo_app.post(apply, {field: uris[1], "destination_mode": "new", "destination_name": "Brand New"})
    assert changed(before, demo_app.playlists()) == {"Brand New": ({uris[1]}, set())}


@pytest.mark.parametrize("destination", [
    {"destination_mode": "existing", "destination_playlist_id": "EMPTY", "destination_playlist_name": "Empty"},
    {"destination_mode": "new", "destination_name": "Brand New"},
])
def test_nothing_is_added_when_nothing_is_ticked(demo_app, adder, destination):
    uris, apply, field = adder
    if "destination_playlist_id" in destination:
        destination = {**destination, "destination_playlist_id": demo_app.id("Empty")}
    before = demo_app.playlists()
    demo_app.post(apply, destination)
    demo_app.post(apply, {**destination, field: a_stranger(demo_app, *uris)})
    assert demo_app.playlists() == before


def test_nothing_is_added_without_somewhere_to_put_it(demo_app, adder):
    uris, apply, field = adder
    before = demo_app.playlists()
    for destination in ({}, {"destination_mode": "existing"}, {"destination_mode": "new", "destination_name": " "}):
        assert demo_app.post(apply, {field: uris[0], **destination}).status_code == 302
    assert demo_app.playlists() == before


def test_find_more_leaves_out_what_was_hidden(demo_app):
    demo_app.scan("/find-more/scan", _adder_params(demo_app, "find_more"))
    first, second, third = app_module._find_more_job.result["artists"][:3]
    before = demo_app.playlists()
    demo_app.post("/find-more/apply", {
        "add": [first["tracks"][0]["uri"], second["tracks"][0]["uri"], third["tracks"][0]["uri"]],
        "snooze": first["tracks"][0]["uri"], "block": second["key"],
        "destination_mode": "existing", "destination_playlist_id": demo_app.id("Empty"), "destination_playlist_name": "Empty",
    })
    assert changed(before, demo_app.playlists()) == {"Empty": ({third["tracks"][0]["uri"]}, set())}


# --- Hiding suggestions ---


def _filter_params(demo_app) -> dict:
    return {
        "playlist_id": demo_app.id("Running"), **CRITERION,
        "destination_mode": "existing", "destination_playlist_id": demo_app.id("Empty"), "destination_playlist_name": "Empty",
    }


HIDERS = {
    "duplicates": ("/duplicates/scan", "/duplicates/remove", "not_duplicate", lambda app: {"playlist_id": [app.id("Running"), app.id("Late Night")]}),
    "playlist-filter": ("/playlist-filter/scan", "/playlist-filter/apply", "ignore", _filter_params),
    "playlist-diff": ("/playlist-diff/scan", "/playlist-diff/add", "snooze", lambda app: {"source_id": app.id("Running"), "target_id": app.id("Empty")}),
    "find-more": ("/find-more/scan", "/find-more/apply", "snooze", lambda app: _adder_params(app, "find_more")),
    "find-more artist": ("/find-more/scan", "/find-more/apply", "block", lambda app: _adder_params(app, "find_more")),
    "album-swap": ("/album-swap/detect", "/album-swap/apply", "keep_id", lambda app: {"playlist_id": app.id("Everything"), "window": "all"}),
    "ranking-check": ("/ranking-check/scan", "/ranking-check/dismiss", "key", lambda app: {
        "tier_id": [app.id(name) for name in TIERS], "year_id": app.id(app.library.years[1])}),
}


@pytest.mark.parametrize("tool", HIDERS)
def test_what_is_hidden_can_be_unhidden(demo_app, tool):
    scan, apply, field, params = HIDERS[tool]
    picker = "/" + scan.split("/")[1]
    before = demo_app.playlists()
    page = demo_app.scan(scan, params(demo_app))
    offered = re.findall(rf'name="{field}" value="([^"]+)"', page)
    assert offered and "Hidden (" not in demo_app.get(picker).text

    demo_app.post(apply, {field: html.unescape(offered[0])})
    assert demo_app.playlists() == before
    page = demo_app.get(picker).text
    assert "Hidden (1)" in page
    assert offered[0] not in re.findall(rf'name="{field}" value="([^"]+)"', demo_app.scan(scan, params(demo_app)))

    form = re.search(r'<form class="match" method="post" action="([^"]+)">(.*?)</form>', page, re.S)
    fields = re.findall(r'type="hidden" name="([^"]+)" value="([^"]*)"', form[2])
    demo_app.post(form[1], {name: html.unescape(value) for name, value in fields})
    assert "Hidden (" not in demo_app.get(picker).text
    assert offered[0] in re.findall(rf'name="{field}" value="([^"]+)"', demo_app.scan(scan, params(demo_app)))


# --- Playlist Filter ---


@pytest.mark.parametrize("mode", ["existing", "new"])
def test_playlist_filter(demo_app, mode):
    destination = (
        {"destination_mode": "new", "destination_name": "Brand New"} if mode == "new"
        else {"destination_mode": "existing", "destination_playlist_id": demo_app.id("Empty"), "destination_playlist_name": "Empty"}
    )
    params = {"playlist_id": demo_app.id("Running"), **CRITERION, **destination}
    before = demo_app.playlists()
    page = demo_app.scan("/playlist-filter/scan", params)
    uris = [m["uri"] for m in app_module._filter_job.result["matches"]]
    assert len(uris) >= 3 and all(uri in page for uri in uris)
    stranger = a_stranger(demo_app, *uris)

    demo_app.post("/playlist-filter/apply", {"track": stranger})
    assert demo_app.playlists() == before

    demo_app.scan("/playlist-filter/scan", params)
    # Ignoring is only offered for a playlist that's already there.
    ignored = {"ignore": uris[1]} if mode == "existing" else {}
    demo_app.post("/playlist-filter/apply", {"track": [uris[0], uris[2], stranger, *ignored.values()], **ignored})
    name = "Empty" if mode == "existing" else "Brand New"
    assert changed(before, demo_app.playlists()) == {name: ({uris[0], uris[2]}, set())}


# --- Playlist Prepend ---


@pytest.fixture
def prepend(demo_app):
    page = demo_app.scan("/playlist-prepend/scan", {"source_id": demo_app.id("New Finds"), "destination_id": demo_app.id("Late Night")})
    uris = [t["uri"] for t in app_module._prepend_job.result["to_add"]]
    assert len(uris) >= 3 and all(uri in page for uri in uris)
    return uris


@pytest.mark.parametrize("take_out", [False, True])
def test_prepend_adds_what_was_ticked_to_the_top(demo_app, prepend, take_out):
    before = demo_app.playlists()
    ticked = {prepend[0], prepend[2]}
    demo_app.post("/playlist-prepend/add", {
        "track": [prepend[0], prepend[2], a_stranger(demo_app, *prepend)], **({"remove_from_source": "1"} if take_out else {}),
    })
    after = demo_app.playlists()
    expected = {"Late Night": (ticked, set())}
    if take_out:
        expected["New Finds"] = (set(), ticked)
    assert changed(before, after) == expected
    assert set(after["Late Night"][:2]) == ticked and after["Late Night"][2:] == before["Late Night"]


def test_prepend_does_nothing_when_nothing_is_ticked(demo_app, prepend):
    before = demo_app.playlists()
    demo_app.post("/playlist-prepend/add", {"track": a_stranger(demo_app, *prepend), "remove_from_source": "1"})
    demo_app.post("/playlist-prepend/add", {"track": prepend[0]})  # the result has been used
    assert demo_app.playlists() == before


# --- Playlist Diff ---


@pytest.fixture
def diff(demo_app):
    page = demo_app.scan("/playlist-diff/scan", {"source_id": demo_app.id("Running"), "target_id": [demo_app.id("Empty"), demo_app.id("New Finds")]})
    uris = [t["uri"] for t in app_module._diff_job.result["missing"]]
    assert len(uris) >= 3 and all(uri in page for uri in uris)
    return uris


def test_diff_adds_each_song_where_it_was_ticked(demo_app, diff):
    before = demo_app.playlists()
    demo_app.post("/playlist-diff/add", {"add": [
        f"{diff[0]}::{demo_app.id('Empty')}",
        f"{diff[1]}::{demo_app.id('New Finds')}",
        f"{diff[2]}::{demo_app.id('Late Night')}",  # not one of the scan's playlists
        f"{a_stranger(demo_app, *diff)}::{demo_app.id('Empty')}",
    ]})
    assert changed(before, demo_app.playlists()) == {"Empty": ({diff[0]}, set()), "New Finds": ({diff[1]}, set())}


def test_diff_does_nothing_when_nothing_is_ticked(demo_app, diff):
    before = demo_app.playlists()
    demo_app.post("/playlist-diff/add", {"snooze": diff[0]})
    demo_app.post("/playlist-diff/add", {"add": f"{diff[1]}::{demo_app.id('Empty')}"})  # the result has been used
    assert demo_app.playlists() == before


# --- Playlist Cleanup ---


@pytest.fixture
def cleanup(demo_app):
    page = demo_app.scan("/playlist-cleanup/scan", {
        "playlist_id": demo_app.id("Running"), "field": "added_date", "operator": "older_than", "value": 1, "value2": "weeks"})
    uris = [r["uri"] for r in app_module._cleanup_job.result["removals"]]
    assert 3 <= len(uris) < len(demo_app.playlists()["Running"]) and all(uri in page for uri in uris)
    return uris


def test_cleanup_removes_what_was_ticked(demo_app, cleanup):
    before = demo_app.playlists()
    kept = next(uri for uri in before["Running"] if uri not in cleanup)
    demo_app.post("/playlist-cleanup/remove", {"track": [cleanup[0], cleanup[2], kept]})
    assert changed(before, demo_app.playlists()) == {"Running": (set(), {cleanup[0], cleanup[2]})}


def test_cleanup_does_nothing_when_nothing_is_ticked(demo_app, cleanup):
    before = demo_app.playlists()
    demo_app.post("/playlist-cleanup/remove")
    demo_app.post("/playlist-cleanup/remove", {"track": cleanup[0]})  # the result has been used
    assert demo_app.playlists() == before


# --- Duplicate Finder ---


@pytest.fixture
def copies(demo_app):
    """What the page lists: each copy's "playlist::uri"."""
    page = demo_app.scan("/duplicates/scan", {"playlist_id": [demo_app.id("Running"), demo_app.id("Late Night")]})
    found = re.findall(r'name="remove"\s+value="([^"]+)"', page)
    assert len(found) >= 4
    return found


def test_duplicates_removes_what_was_ticked(demo_app, copies):
    before = demo_app.playlists()
    running = demo_app.id("Running")
    ticked = next(copy for copy in copies if copy.startswith(running))
    unlisted = f"{running}::{next(uri for uri in before['Running'] if not any(uri in copy for copy in copies))}"
    demo_app.post("/duplicates/remove", {"remove": [ticked, unlisted]})
    assert changed(before, demo_app.playlists()) == {"Running": (set(), {ticked.split("::")[1]})}


def test_duplicates_does_nothing_when_nothing_is_ticked(demo_app, copies):
    before = demo_app.playlists()
    demo_app.post("/duplicates/remove")
    demo_app.post("/duplicates/remove", {"remove": copies})  # the result has been used
    assert demo_app.playlists() == before


# --- Album Swap ---


@pytest.fixture
def swaps(demo_app):
    page = demo_app.scan("/album-swap/detect", {"playlist_id": demo_app.id("Everything"), "window": "all"})
    found = app_module._swap_job.result["swaps"]
    assert len(found) >= 2 and all(f'value="{s["id"]}"' in page for s in found)
    return found


def test_album_swap_swaps_what_was_ticked(demo_app, swaps):
    before = demo_app.playlists()["Everything"]
    first, second = swaps[:2]
    demo_app.post("/album-swap/apply", {"swap_id": [first["id"], second["id"], "nope"], "keep_id": second["id"]})
    single, album = first["single"]["uri"], first["album_track"]["uri"]
    after = demo_app.playlists()["Everything"]
    assert after != before
    assert after[first["position"]] == album
    assert [uri for uri in after if uri != album] == [uri for uri in before if uri not in (single, album)]


def test_album_swap_does_nothing_when_nothing_is_ticked(demo_app, swaps):
    before = demo_app.playlists()
    assert demo_app.post("/album-swap/apply", {"swap_id": "nope"}).status_code == 302
    demo_app.post("/album-swap/apply", {"keep_id": swaps[0]["id"]})
    demo_app.post("/album-swap/apply", {"swap_id": swaps[1]["id"]})  # the result has been used
    assert demo_app.playlists() == before


# --- Ranking Check ---


@pytest.fixture
def ranked(demo_app):
    """A song Ranking Check offers to move."""
    demo_app.scan("/ranking-check/scan", {
        "tier_id": [demo_app.id(name) for name in TIERS], "year_id": demo_app.id(demo_app.library.years[1])})
    return next(r for r in app_module._ranking_job.result["results"] if r["moves"] and not r["is_local"])


def test_ranking_check_moves_the_song_it_was_asked_to(demo_app, ranked):
    before = demo_app.playlists()
    tier = ranked["moves"][0]["tier"]
    demo_app.post("/ranking-check/move", {"key": ranked["key"], "tier": tier})
    after = demo_app.playlists()
    assert after != before
    for i, name in enumerate(TIERS):
        uris = set(ranked["tier_uris"].get(i, []))
        assert set(before[name]) ^ set(after[name]) <= uris | {ranked["uri"]}
        assert bool(set(after[name]) & (uris | {ranked["uri"]})) == (i == tier)
    assert {name for name in changed(before, after)} <= set(TIERS)

    demo_app.post("/ranking-check/move", {"key": ranked["key"], "tier": ranked["moves"][-1]["tier"]})  # already moved
    assert demo_app.playlists() == after


def _move(demo_app, song, action="move", **form):
    return demo_app.browser.post(
        f"/ranking-check/{action}", data={"key": song["key"], **form}, headers={"Accept": "application/json"})


def _moving_between_tiers():
    """Songs Ranking Check offers to take out of one ranking playlist and put in another."""
    return [r for r in app_module._ranking_job.result["results"]
            if not r["is_local"] and len(r["tier_uris"]) == 1 and any(m["tier"] not in r["tier_uris"] for m in r["moves"])]


def test_undo_puts_a_moved_song_back_where_it_was(demo_app, ranked):
    before = demo_app.playlists()
    for song in [r for r in app_module._ranking_job.result["results"] if r["moves"] and not r["is_local"]][:12]:
        for move in song["moves"]:
            assert _move(demo_app, song, tier=move["tier"]).json["status"]["kind"] == "moved"
            assert demo_app.playlists() != before
            assert _move(demo_app, song, "undo").json == {"ok": True, "status": None}
            assert demo_app.playlists() == before
    assert _move(demo_app, song, "undo").status_code == 409  # nothing left to undo
    assert demo_app.playlists() == before


def test_undoing_moves_in_the_order_they_were_made(demo_app, ranked):
    before = demo_app.playlists()
    songs = [r for r in app_module._ranking_job.result["results"] if 0 in r["tier_uris"] and not r["is_local"]]
    assert len(songs) == 2
    for song in songs:  # both out of Tier 1, so the first one's old position no longer fits
        _move(demo_app, song, tier=next(m["tier"] for m in song["moves"] if m["tier"] != 0))
    for song in songs:
        _move(demo_app, song, "undo")
    assert demo_app.playlists() == before


def test_undo_when_the_removal_is_no_longer_kept(demo_app, ranked):
    before = demo_app.playlists()
    song = _moving_between_tiers()[0]
    _move(demo_app, song, tier=next(m["tier"] for m in song["moves"] if m["tier"] not in song["tier_uris"]))
    removal_history.HISTORY_PATH.unlink()
    _move(demo_app, song, "undo")
    assert {name: sorted(uris) for name, uris in demo_app.playlists().items()} == {
        name: sorted(uris) for name, uris in before.items()}


def test_an_undo_that_fails_halfway_can_be_tried_again(demo_app, ranked, monkeypatch):
    before = demo_app.playlists()
    song = _moving_between_tiers()[0]
    _move(demo_app, song, tier=next(m["tier"] for m in song["moves"] if m["tier"] not in song["tier_uris"]))
    with monkeypatch.context() as patch:
        patch.setattr(duplicates, "remove_from_playlists", lambda *_, **__: 1 / 0)
        assert _move(demo_app, song, "undo").status_code == 502
    assert _move(demo_app, song, "undo").json["ok"]
    assert demo_app.playlists() == before


def test_ranking_check_only_makes_moves_it_offered(demo_app, ranked):
    before = demo_app.playlists()
    offered = {m["tier"] for m in ranked["moves"]}
    for form in ({}, {"key": "nope", "tier": 0}, {"key": ranked["key"]}, {"key": ranked["key"], "tier": 9},
                 *({"key": ranked["key"], "tier": i} for i in range(4) if i not in offered)):
        assert demo_app.post("/ranking-check/move", form).status_code == 302
    assert demo_app.playlists() == before


# --- Liked Songs Sync, which has no boxes to tick: it makes the changes shown ---


def test_liked_songs_sync_makes_the_changes_it_showed(demo_app):
    before = demo_app.playlists()
    demo_app.scan("/liked-songs-sync/diff", {"playlist_id_1": demo_app.id("Running"), "playlist_id_2": demo_app.id("Late Night")})
    to_add, to_remove = app_module._sync_job.result
    assert to_add and to_remove
    demo_app.post("/liked-songs-sync/apply")
    after = demo_app.playlists()
    assert changed(before, after) == {"Liked Songs": (to_add, to_remove)}
    assert set(after["Liked Songs"]) == set(before["Running"]) | set(before["Late Night"])


def test_liked_songs_sync_does_nothing_without_a_result(demo_app):
    before = demo_app.playlists()
    demo_app.post("/liked-songs-sync/apply")
    assert demo_app.playlists() == before


# --- Playlist Reorder ---


def test_reorder_only_does_what_was_chosen(demo_app):
    before = demo_app.playlists()
    demo_app.scan("/playlist-reorder/scan", {"playlist_id": demo_app.id("Running"), "mode": "sort", "sort_field": "title", "sort_dir": "asc"})
    for form in ({}, {"destination": "elsewhere"}, {"destination": "new", "name": " "}):
        assert demo_app.post("/playlist-reorder/apply", form).location == "/playlist-reorder"
    assert demo_app.playlists() == before

    demo_app.finish(demo_app.post("/playlist-reorder/apply", {"destination": "new", "name": "Sorted"}))
    after = demo_app.playlists()
    assert set(changed(before, after)) == {"Sorted"}
    assert sorted(after["Sorted"]) == sorted(before["Running"]) and after["Sorted"] != before["Running"]


def test_reorder_does_nothing_without_a_result(demo_app):
    before = demo_app.playlists()
    assert demo_app.post("/playlist-reorder/apply", {"destination": "in_place"}).location == "/playlist-reorder"
    assert demo_app.playlists() == before


# --- Removal History ---


@pytest.fixture
def removed(demo_app):
    """Three songs taken out of Running, and the history entry for them."""
    uris = demo_app.playlists()["Running"][:3]
    return playlist_cleanup.remove_tracks(demo_app.spotify, demo_app.id("Running"), uris), uris


def test_removal_history_puts_back_what_was_ticked(demo_app, removed):
    entry_id, uris = removed
    before = demo_app.playlists()
    page = demo_app.get("/removal-history").text
    keys = re.findall(r'name="track"\s+value="([^"]+)"', page)
    assert len(keys) == 3
    demo_app.post(f"/removal-history/{entry_id}/restore", {"track": [keys[1], f"{demo_app.id('Late Night')}::0"]})
    position = int(keys[1].split("::")[1])
    assert changed(before, demo_app.playlists()) == {"Running": ({uris[position]}, set())}


def test_removal_history_does_nothing_when_nothing_is_ticked(demo_app, removed):
    entry_id, _ = removed
    before = demo_app.playlists()
    demo_app.post(f"/removal-history/{entry_id}/restore")
    demo_app.post(f"/removal-history/{entry_id}/restore", {"track": "nope"})
    demo_app.post("/removal-history/nope/restore", {"all": "1"})
    assert demo_app.playlists() == before
    assert removal_history.restore(demo_app.spotify, entry_id)["playlists"]  # all still there to put back


# --- Snapshots ---


@pytest.fixture
def snapshot(demo_app):
    """Running's snapshot address, from before its first three songs went, and those songs."""
    running = demo_app.library.playlist_named("Running")
    tracks = [track_dict(e["track"], e["added_at"]) for e in running["entries"]]
    snapshot_id = snapshots.record(running["id"], "Running", tracks, "daily")["id"]
    uris = demo_app.playlists()["Running"][:3]
    demo_app.spotify.playlist_remove_all_occurrences_of_items(running["id"], uris)
    return f"/snapshots/{running['id']}/{snapshot_id}", uris


def test_a_snapshot_puts_back_what_was_ticked(demo_app, snapshot):
    path, uris = snapshot
    before = demo_app.playlists()
    page = demo_app.scan(path)
    indices = re.findall(r'name="track" value="(\d+)"', page)
    assert indices == ["0", "1", "2"]
    # 5 is a song that's still in the playlist.
    demo_app.finish(demo_app.post(path + "/restore", {"track": ["1", "5", "999", "nope"]}))
    assert changed(before, demo_app.playlists()) == {"Running": ({uris[1]}, set())}


def test_a_snapshot_does_nothing_when_nothing_is_ticked(demo_app, snapshot):
    path, _ = snapshot
    before = demo_app.playlists()
    assert demo_app.post(path + "/restore").status_code == 302
    assert demo_app.post(path + "/restore", {"track": "nope"}).status_code == 302
    assert demo_app.post(path + "/rollback").status_code == 302
    assert demo_app.playlists() == before


def test_rolling_back_makes_the_change_that_was_shown(demo_app, snapshot):
    path, uris = snapshot
    demo_app.scan(path)
    signature = re.search(r'name="signature" value="([^"]+)"', demo_app.get(path + "/rollback").text)[1]

    # The playlist changes after the page was opened, so nothing's done.
    running = demo_app.id("Running")
    demo_app.spotify.playlist_add_items(running, [a_stranger(demo_app)])
    before = demo_app.playlists()
    demo_app.finish(demo_app.post(path + "/rollback", {"signature": signature}))
    assert demo_app.playlists() == before

    demo_app.scan(path)
    signature = re.search(r'name="signature" value="([^"]+)"', demo_app.get(path + "/rollback").text)[1]
    demo_app.finish(demo_app.post(path + "/rollback", {"signature": signature}))
    after = demo_app.playlists()
    assert set(changed(before, after)) == {"Running"}
    assert after["Running"] == uris + before["Running"][:-1]


# --- The homepage's ranking buttons and playlist list ---


@pytest.fixture
def playing(demo_app):
    """An unranked song, on the homepage."""
    settings_store.put("default:ranking_check", tool_defaults.validate("ranking_check", [{"id": demo_app.id(n), "name": n} for n in TIERS]))
    before = demo_app.playlists()
    uri = next(u for u in before["Everything"] if not any(u in before[name] for name in TIERS))
    demo_app.spotify.show(demo_app.library.tracks[uri])
    assert demo_app.get("/api/now-playing").json["track"]["uri"] == uri
    return uri


def test_the_homepage_ranks_only_the_song_shown(demo_app, playing):
    before = demo_app.playlists()
    stranger = a_stranger(demo_app, playing)
    tier = demo_app.id(TIERS[1])
    assert demo_app.post("/now-playing/rank", {"uri": stranger, "tier_id": tier}).status_code == 404
    assert demo_app.post("/now-playing/rank", {"uri": playing, "tier_id": demo_app.id("Running")}).status_code == 409
    # The page thought it was ranked somewhere it isn't.
    assert demo_app.post("/now-playing/rank", {"uri": playing, "tier_id": tier, "shown_id": demo_app.id(TIERS[2])}).status_code == 409
    assert demo_app.playlists() == before
    assert demo_app.post("/now-playing/rank", {"uri": playing, "tier_id": tier}).status_code == 200
    assert changed(before, demo_app.playlists()) == {TIERS[1]: ({playing}, set())}


def test_the_homepage_adds_only_the_song_shown(demo_app, playing):
    before = demo_app.playlists()
    empty = demo_app.id("Empty")
    assert demo_app.post("/now-playing/add", {"uri": a_stranger(demo_app, playing), "playlist_id": empty}).status_code == 404
    for playlist_id in ("", demo_app.id(TIERS[1]), demo_app.id("A Friend's Mix")):
        assert demo_app.post("/now-playing/add", {"uri": playing, "playlist_id": playlist_id}).status_code == 400
    assert demo_app.playlists() == before
    for _ in range(2):  # the second time it's already there
        assert demo_app.post("/now-playing/add", {"uri": playing, "playlist_id": empty}).status_code == 200
    assert changed(before, demo_app.playlists()) == {"Empty": ({playing}, set())}


# --- Cascade, which shows the same forms one after another ---


def _cascade_steps(demo_app) -> list[dict]:
    running, late_night, empty = (demo_app.id(name) for name in ("Running", "Late Night", "Empty"))
    return [
        {"type": "duplicates", "playlist_ids": [running, late_night]},
        {"type": "playlist_filter", "playlist_ids": [running], "criteria": [{**CRITERION, "value2": None}],
         "destination_mode": "existing", "destination_playlist_id": empty, "destination_playlist_name": "Empty"},
        # The condition is for what to keep.
        {"type": "playlist_cleanup", "playlist_id": running, "field": "added_date", "operator": "older_than", "value": "1", "value2": "weeks"},
        {"type": "playlist_diff", "source_ids": [late_night], "target_ids": [empty]},
    ]


def test_cascade_does_nothing_when_nothing_is_ticked(demo_app):
    before = demo_app.playlists()
    page = demo_app.finish(demo_app.post("/cascade/start", {"steps": json.dumps(_cascade_steps(demo_app))}))
    copies = re.findall(r'name="remove"\s+value="([^"]+)"', page)
    assert copies
    assert demo_app.post("/cascade/step/apply").location == "/cascade/step"
    # The last of Running is the newest, which Cleanup offers to remove.
    for uri in (before["Running"][0], before["Running"][-1], before["Late Night"][0]):
        assert uri in demo_app.get("/cascade/step").text
        location = demo_app.post("/cascade/step/apply").location
    assert location == "/cascade/done"
    assert demo_app.get("/cascade/done").status_code == 200
    assert demo_app.playlists() == before


def test_each_cascade_step_only_does_what_was_ticked(demo_app):
    page = demo_app.finish(demo_app.post("/cascade/start", {"steps": json.dumps(_cascade_steps(demo_app))}))
    running, empty = demo_app.id("Running"), demo_app.id("Empty")
    stranger = a_stranger(demo_app)

    def apply(form: dict) -> dict:
        before = demo_app.playlists()
        assert demo_app.post("/cascade/step/apply", form).status_code == 302
        return changed(before, demo_app.playlists())

    copies = re.findall(r'name="remove"\s+value="([^"]+)"', page)
    ticked = next(copy for copy in copies if copy.startswith(running))
    assert apply({"remove": [ticked]}) == {"Running": (set(), {ticked.split("::")[1]})}

    demo_app.get("/cascade/step")
    first = demo_app.playlists()["Running"][0]
    assert apply({"track": [first, stranger]}) == {"Empty": ({first}, set())}

    page = demo_app.get("/cascade/step").text
    kept, *_, newest = demo_app.playlists()["Running"]
    assert newest in page and kept not in page
    assert apply({"track": [newest, kept]}) == {"Running": (set(), {newest})}

    page = demo_app.get("/cascade/step").text
    missing = demo_app.playlists()["Late Night"][0]
    assert missing in page
    assert apply({"add_0": f"{missing}::{empty}", "add_1": "", "add_2": f"{stranger}::{empty}"}) == {"Empty": ({missing}, set())}
