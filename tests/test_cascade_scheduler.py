"""The daily Cascade scan: when it runs, which steps it runs, and telling
whether it found anything new."""

from __future__ import annotations

import pytest

import core.cascade_scheduler as cascade_scheduler
import core.settings_store as settings_store
import playlists.cascade as cascade
from conftest import make_track


# --- Turning it on and off while the app is running ------------------------------


@pytest.fixture
def scans(monkeypatch) -> list:
    """The scans that ran. One is due at any time of day."""
    settings_store.put("cascade_auto_hour", 0)
    ran = []
    monkeypatch.setattr(cascade_scheduler, "run_daily_scan", ran.append)
    return ran


def test_the_switch_takes_effect_at_the_next_check(scans):
    cascade_scheduler._maybe_run("steps")
    assert scans == []  # off until it's turned on
    settings_store.put("cascade_auto_enabled", True)
    cascade_scheduler._maybe_run("steps")
    assert scans == ["steps"]
    settings_store.put("cascade_auto_enabled", False)
    cascade_scheduler._maybe_run("steps")
    assert scans == ["steps"]


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("owner", ["owner", None])
def test_the_scheduler_only_needs_an_owner_to_start(real_start_scheduler, monkeypatch, enabled, owner):
    started = []

    class Thread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            started.append(True)

    monkeypatch.setattr(cascade_scheduler.threading, "Thread", Thread)
    monkeypatch.setattr(cascade_scheduler, "_scheduler_started", False)
    settings_store.put("cascade_auto_enabled", enabled)
    if owner:
        monkeypatch.setenv("SPOTIFY_OWNER_ID", owner)
    real_start_scheduler(lambda sp: None)
    assert started == ([True] if owner else [])


# --- On or off, and when -----------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [("1", True), ("true", True), (" YES ", True), ("0", False), ("no", False), ("on", False), ("", False), (None, False)],
)
def test_on_or_off_from_the_environment(monkeypatch, value, expected):
    if value is not None:
        monkeypatch.setenv("CASCADE_AUTO_ENABLED", value)
    assert cascade_scheduler._auto_enabled() is expected


def test_saved_settings_win_over_the_environment(monkeypatch):
    for name, value in [("ENABLED", "true"), ("HOUR", "5"), ("SCHEDULE", '{"mon": 5}')]:
        monkeypatch.setenv(f"CASCADE_AUTO_{name}", value)
    before = cascade_scheduler.schedule_settings()
    assert (before["enabled"], before["hour"], before["schedule"]) == (True, 5, {"mon": 5})

    settings_store.put("cascade_auto_enabled", False)
    settings_store.put("cascade_auto_hour", 0)
    settings_store.put("cascade_auto_schedule", {"tue": 7})
    after = cascade_scheduler.schedule_settings()
    assert (after["enabled"], after["hour"], after["schedule"]) == (False, 0, {"tue": 7})

    settings_store.put("cascade_auto_schedule", {})  # every day, not the environment's days
    assert cascade_scheduler._configured_schedule() == {}


HOURS = [("0", 0), ("23", 23), (" 9 ", 9), ("24", 23), ("-1", 0)]


@pytest.mark.parametrize("value, expected", [*HOURS, ("", 8), ("nine", 8), ("9.5", 8), (None, 8)])
def test_the_hour(monkeypatch, value, expected):
    if value is not None:
        monkeypatch.setenv("CASCADE_AUTO_HOUR", value)
    assert cascade_scheduler._configured_hour() == expected


def test_a_saved_hour_is_kept_within_the_day():
    settings_store.put("cascade_auto_hour", 99)
    assert cascade_scheduler._configured_hour() == 23


@pytest.mark.parametrize(
    "value, expected",
    [
        ('{"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7}', dict(enumerate(range(1, 8)))),
        ('{"Monday": 9, " TUES ": "10", "wEd": 11}', {0: 9, 1: 10, 2: 11}),
        ('{"mon": 24, "tue": -1}', {0: 23, 1: 0}),
        ('{"someday": 9, "mon": "nine", "tue": null, "wed": 9}', {2: 9}),
        ("not json", {}),
        ('["mon"]', {}),
        ("9", {}),
        ("", {}),
        (None, {}),
    ],
)
def test_the_schedule(monkeypatch, value, expected):
    if value is not None:
        monkeypatch.setenv("CASCADE_AUTO_SCHEDULE", value)
    assert cascade_scheduler._configured_schedule() == expected


def test_which_days_it_runs():
    settings_store.put("cascade_auto_hour", 6)
    assert [cascade_scheduler._target_hour_for(day) for day in range(7)] == [6] * 7
    settings_store.put("cascade_auto_schedule", {"mon": 0, "sun": 20})
    assert [cascade_scheduler._target_hour_for(day) for day in range(7)] == [0, None, None, None, None, None, 20]


@pytest.mark.parametrize(
    "environment, expected",
    [
        ({}, {}),
        ({"ENABLED": "", "HOUR": " ", "SCHEDULE": ""}, {}),
        (
            {"ENABLED": "Yes", "HOUR": "30", "SCHEDULE": '{"Friday": 30, "someday": 1}'},
            {"cascade_auto_enabled": True, "cascade_auto_hour": 23, "cascade_auto_schedule": {"fri": 23}},
        ),
        ({"ENABLED": "off", "HOUR": "nine", "SCHEDULE": "not json"}, {"cascade_auto_enabled": False}),
        ({"SCHEDULE": '{"someday": 1}'}, {}),
        ({"SCHEDULE": "[]"}, {}),
    ],
)
def test_settings_copied_from_the_environment(monkeypatch, environment, expected):
    for name, value in environment.items():
        monkeypatch.setenv(f"CASCADE_AUTO_{name}", value)
    assert cascade_scheduler.env_settings() == expected


# --- Which steps it runs -----------------------------------------------------------

A, B = {"id": "a", "name": "A"}, {"id": "b", "name": "B"}
CRITERION = {"field": "release_year", "operator": "between", "value": "2020", "value2": "2022"}
FILTER = {"type": "playlist_filter", "sources": [A], "criteria": [CRITERION]}
FILTER_RUN = {
    "type": "playlist_filter",
    "playlist_ids": ["a"],
    "criteria": [CRITERION],
    "destination_mode": "existing",
    "destination_playlist_id": None,
    "destination_playlist_name": None,
    "destination_name": None,
}


@pytest.mark.parametrize(
    "saved, run",
    [
        ({"type": "duplicates", "playlists": [A, B]}, {"type": "duplicates", "playlist_ids": ["a", "b"]}),
        (
            {**FILTER, "destMode": "existing", "destPlaylistId": "b", "destPlaylistName": "B"},
            {**FILTER_RUN, "destination_playlist_id": "b", "destination_playlist_name": "B"},
        ),
        ({**FILTER, "destPlaylistId": "b"}, {**FILTER_RUN, "destination_playlist_id": "b"}),
        ({**FILTER, "destMode": "new", "destNewName": "New"}, {**FILTER_RUN, "destination_mode": "new", "destination_name": "New"}),
        ({**FILTER, "destMode": "this_year"}, {**FILTER_RUN, "destination_mode": "this_year"}),
        ({"type": "playlist_cleanup", "playlistId": "a", **CRITERION}, {"type": "playlist_cleanup", "playlist_id": "a", **CRITERION}),
        (
            {"type": "playlist_diff", "sources": [A], "targets": [B]},
            {"type": "playlist_diff", "source_ids": ["a"], "target_ids": ["b"]},
        ),
        ({"type": "sync", "id1": "a", "id2": "b"}, {"type": "sync", "playlist_id_1": "a", "playlist_id_2": "b"}),
    ],
)
def test_saved_steps_are_turned_into_runnable_ones(saved, run):
    assert cascade_scheduler.canonicalize_default_cascade([saved]) == [run]


def test_incomplete_steps_are_dropped():
    complete = {"type": "duplicates", "playlists": [A, B]}
    incomplete = [
        {"type": "duplicates"},
        {"type": "duplicates", "playlists": [A]},
        {**FILTER, "sources": [], "destPlaylistId": "b"},
        FILTER,
        {**FILTER, "destMode": "existing", "destNewName": "New"},
        {**FILTER, "destMode": "new", "destPlaylistId": "b"},
        {"type": "playlist_cleanup", **CRITERION},
        {"type": "playlist_diff", "sources": [A]},
        {"type": "playlist_diff", "targets": [B]},
        {"type": "sync", "id1": "a"},
        {"type": "sync", "id2": "b"},
        {"type": "unknown"},
    ]
    for step in incomplete:
        assert cascade_scheduler.canonicalize_default_cascade([step, complete]) == [
            {"type": "duplicates", "playlist_ids": ["a", "b"]}
        ], step


# --- What it found -----------------------------------------------------------------


class FakeCache:
    """The playlists a scan has already fetched."""

    def __init__(self, liked: set[str], **playlists: list[dict]) -> None:
        self.liked = liked
        self.tracks = playlists

    def playlist(self, playlist_id: str) -> dict:
        return {"id": playlist_id, "name": playlist_id.upper(), "tracks": self.tracks[playlist_id]}

    def playlists(self, playlist_ids: list[str]) -> list[dict]:
        return [self.playlist(i) for i in playlist_ids]

    def liked_song_uris(self) -> set[str]:
        return self.liked


DUPLICATES = {"type": "duplicates", "playlist_ids": ["a", "b"]}
CLEANUP = {"type": "playlist_cleanup", "playlist_id": "a", **CRITERION}
DIFF = {"type": "playlist_diff", "source_ids": ["a"], "target_ids": ["b"]}
SYNC = {"type": "sync", "playlist_id_1": "a", "playlist_id_2": "b"}


@pytest.mark.parametrize(
    "step, count, detail, found",
    [
        (DUPLICATES, 1, "1 duplicate track(s)", ["both", "both"]),
        (
            {**FILTER_RUN, "destination_playlist_id": "b", "destination_playlist_name": "B"},
            1,
            '1 matching track(s) for "B"',
            ["new"],
        ),
        (
            {**FILTER_RUN, "destination_mode": "new", "destination_name": "New"},
            2,
            '2 matching track(s) for "New"',
            ["both", "new"],
        ),
        (CLEANUP, 1, '1 track(s) to remove from "A"', ["old"]),
        (DIFF, 2, "2 missing track(s)", ["new", "old"]),
        (SYNC, 3, "2 to add, 1 to remove", ["+new", "+old", "-liked only"]),
    ],
)
def test_summaries(step, count, detail, found):
    both, new, old = make_track("both", uri="both"), make_track("new", uri="new"), make_track("old", uri="old", release_year=1990)
    result = cascade.scan_step(FakeCache({"both", "liked only"}, a=[both, new, old], b=[both]), step)
    assert cascade_scheduler._summarize_step(step, result) == {
        "type": step["type"],
        "label": cascade.STEP_LABELS[step["type"]],
        "count": count,
        "detail": detail,
    }
    assert sorted(set(cascade_scheduler._result_item_uris(step, result))) == sorted(set(found))


def test_nothing_found_counts_as_0():
    cache = FakeCache(set(), a=[], b=[])
    for step in (DUPLICATES, FILTER_RUN | {"destination_mode": "new"}, CLEANUP, DIFF, SYNC):
        assert cascade_scheduler._summarize_step(step, cascade.scan_step(cache, step))["count"] == 0


def removals(*uris: str) -> dict:
    return {"playlist_name": "A", "removals": [{"uri": uri} for uri in uris]}


def signature(*found: tuple[dict, object]) -> str:
    return cascade_scheduler._run_signature([step for step, _ in found], [result for _, result in found])


def test_the_same_songs_in_any_order_are_nothing_new():
    assert signature((CLEANUP, removals("x", "y"))) == signature((CLEANUP, removals("y", "x")))
    songs = [{"releases": [{"uri": "x"}, {"uri": "y"}]}, {"releases": [{"uri": "z"}]}]
    assert signature((DUPLICATES, songs)) == signature((DUPLICATES, songs[::-1]))


def test_anything_different_is_new():
    signatures = [
        signature((CLEANUP, removals())),
        signature((CLEANUP, removals("x"))),
        signature((CLEANUP, removals("y"))),
        signature((CLEANUP, removals("x", "y"))),
        signature((CLEANUP, removals()), (CLEANUP, removals("x"))),
        signature((DIFF, {"missing": [{"uri": "x"}]})),
        signature((DUPLICATES, [{"releases": [{"uri": "x"}, {"uri": "y"}]}])),
        signature((DUPLICATES, [{"releases": [{"uri": "x"}, {"uri": "z"}]}])),
        signature((SYNC, {"to_add": ["x"], "to_remove": []})),
        signature((SYNC, {"to_add": [], "to_remove": ["x"]})),
    ]
    assert len(set(signatures)) == len(signatures)
