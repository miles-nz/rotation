from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from conftest import make_track

import playlists.removal_history as removal_history

A, B, C = (make_track(name, uri=name) for name in "abc")


def snapshot(*removed_uris: str, playlist_id: str = "id") -> dict:
    return removal_history.snapshot_removed(playlist_id, "Playlist", [A, B, C], removed_uris)


# --- What was removed ------------------------------------------------------------


def test_snapshot_lists_every_copy_with_its_position():
    local = make_track("local", uri="local", is_local=True, album=None)
    assert removal_history.snapshot_removed("id", "Playlist", [A, B, A, local, C], ["local", "a", "not there"]) == {
        "playlist_id": "id",
        "playlist_name": "Playlist",
        "original_uris": ["a", "b", "a", "local", "c"],
        "removed": [
            {
                "position": position,
                "uri": name,
                "name": name,
                "artists": "Artist",
                "album": album,
                "is_local": is_local,
                "status": "removed",
            }
            for position, name, album, is_local in [
                (0, "a", "Album", False),
                (2, "a", "Album", False),
                (3, "local", "", True),
            ]
        ],
    }


# --- The history ------------------------------------------------------------------


def test_a_removal_is_saved():
    entry_id = removal_history.record("Playlist Cleanup", [snapshot("a"), snapshot("b", playlist_id="other")])
    [entry] = removal_history.load_history()
    created = datetime.strptime(entry.pop("created_at"), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert abs(datetime.now(timezone.utc) - created) < timedelta(minutes=1)
    assert entry == {
        "id": entry_id,
        "source": "Playlist Cleanup",
        "playlists": [snapshot("a"), snapshot("b", playlist_id="other")],
    }


def test_playlists_with_nothing_removed_are_left_out():
    removal_history.record("Duplicate Finder", [snapshot(playlist_id="untouched"), snapshot("a")])
    [entry] = removal_history.load_history()
    assert [p["playlist_id"] for p in entry["playlists"]] == ["id"]


def test_nothing_is_saved_when_nothing_was_removed():
    assert removal_history.record("Duplicate Finder", []) is None
    assert removal_history.record("Duplicate Finder", [snapshot(), snapshot("not there")]) is None
    assert not removal_history.HISTORY_PATH.exists()


def test_the_20_newest_entries_are_kept_newest_first():
    ids = [removal_history.record(f"Removal {n}", [snapshot("a")]) for n in range(22)]
    assert len(set(ids)) == 22
    assert [e["id"] for e in removal_history.load_history()] == ids[:1:-1]


def test_no_history_yet():
    assert removal_history.load_history() == []


@pytest.mark.parametrize("contents", ["", "not json", '[{"id": "cut off'])
def test_an_unreadable_history_starts_again(contents):
    removal_history.HISTORY_PATH.write_text(contents)
    assert removal_history.load_history() == []
    entry_id = removal_history.record("Playlist Cleanup", [snapshot("a")])
    assert [e["id"] for e in removal_history.load_history()] == [entry_id]


# --- Putting songs back ------------------------------------------------------------


@pytest.mark.parametrize(
    "positions, runs",
    [
        ([], []),
        ([4], [[4]]),
        ([0, 1, 2], [[0, 1, 2]]),
        ([0, 2, 3, 7, 8, 9, 11], [[0], [2, 3], [7, 8, 9], [11]]),
    ],
)
def test_contiguous_runs(positions, runs):
    found = removal_history._contiguous_runs([{"position": p} for p in positions])
    assert [[e["position"] for e in run] for run in found] == runs
