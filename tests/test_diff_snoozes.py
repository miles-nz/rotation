from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import make_track

import playlists.diff_snoozes as diff_snoozes

A, B = (make_track(name, uri=name) for name in "ab")


def write(**days_left: float) -> None:
    """Saves a snooze for each uri, with this many days left (negative for
    one that's run out)."""
    now = datetime.now(timezone.utc)
    snoozes = {
        uri: {
            "uri": uri,
            "name": uri,
            "artists": "Artist",
            "album": "Album",
            "until": (now + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        for uri, days in days_left.items()
    }
    diff_snoozes.SNOOZE_PATH.write_text(json.dumps(snoozes))


def in_file() -> set[str]:
    return set(json.loads(diff_snoozes.SNOOZE_PATH.read_text()))


def days_left(uri: str) -> float:
    until = datetime.strptime(diff_snoozes.active()[uri]["until"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return (until - datetime.now(timezone.utc)).total_seconds() / 86400


def test_snoozing_hides_songs_for_30_days():
    assert diff_snoozes.snooze([A, make_track("b", uri="b", album=None)]) == 2
    assert days_left("a") == pytest.approx(30, abs=0.01)
    saved = diff_snoozes.active()
    assert {k: v for k, v in saved["a"].items() if k != "until"} == {
        "uri": "a",
        "name": "a",
        "artists": "Artist",
        "album": "Album",
    }
    assert saved["b"]["album"] == ""


def test_snoozing_nothing():
    assert diff_snoozes.snooze([]) == 0
    assert diff_snoozes.active() == {}


def test_snoozing_again_restarts_the_30_days_for_that_song_only():
    write(a=3, b=5)
    assert diff_snoozes.snooze([A]) == 1
    assert days_left("a") == pytest.approx(30, abs=0.01)
    assert days_left("b") == pytest.approx(5, abs=0.01)


def test_unsnooze():
    diff_snoozes.snooze([A, B])
    diff_snoozes.unsnooze("a")
    assert set(diff_snoozes.active()) == {"b"}
    diff_snoozes.unsnooze("a")
    diff_snoozes.unsnooze("never snoozed")
    assert set(diff_snoozes.active()) == {"b"}


def test_expired_snoozes_are_dropped_from_the_file():
    write(old=-0.01, current=0.01)
    assert set(diff_snoozes.active()) == {"current"}
    assert in_file() == {"current"}


def test_list_active_is_soonest_to_expire_first():
    write(last=20, expired=-1, first=1, middle=10)
    assert [s["uri"] for s in diff_snoozes.list_active()] == ["first", "middle", "last"]


def test_nothing_snoozed_yet():
    assert diff_snoozes.active() == {}
    assert diff_snoozes.list_active() == []
    diff_snoozes.unsnooze("a")
    assert not diff_snoozes.SNOOZE_PATH.exists()


@pytest.mark.parametrize("contents", ["", "not json", '{"a": {"uri": "cut off'])
def test_an_unreadable_file_starts_again(contents):
    diff_snoozes.SNOOZE_PATH.write_text(contents)
    assert diff_snoozes.active() == {}
    diff_snoozes.snooze([A])
    assert set(diff_snoozes.active()) == in_file() == {"a"}
