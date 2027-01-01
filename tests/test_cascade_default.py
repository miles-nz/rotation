"""The saved default Cascade: what it keeps, and what a run or scan gets."""

from __future__ import annotations

import pytest

import app as app_module
import core.cascade_scheduler as cascade_scheduler
import core.settings_store as settings_store
import core.tool_defaults as tool_defaults

A, B, C = ({"id": i, "name": i.upper()} for i in "abc")
CRITERION = {"field": "release_year", "operator": "is", "value": "2020", "value2": None}
STEPS = [
    {"type": "sync", "id1": "a", "name1": "A", "id2": "b", "name2": "B"},
    {"type": "duplicates", "playlists": [A, B]},
    {"type": "playlist_diff", "sources": [A], "targets": [B, C]},
    {"type": "playlist_cleanup", "playlistId": "a", "playlistName": "A", **CRITERION},
    {
        "type": "playlist_filter", "sources": [A], "criteria": [CRITERION], "destMode": "existing",
        "destPlaylistId": "c", "destPlaylistName": "C", "destNewName": None,
    },
]


def _save(steps):
    settings_store.put("default:cascade", tool_defaults.validate("cascade", steps))


def test_it_keeps_each_steps_settings():
    _save(STEPS)
    # A tool's own default, set or not, makes no difference.
    settings_store.put("default:duplicates", [B, C])
    assert app_module._default_cascade_steps("sp") == STEPS
    runnable = cascade_scheduler.canonicalize_default_cascade(STEPS)
    assert [s["type"] for s in runnable] == [s["type"] for s in STEPS]
    assert runnable[1] == {"type": "duplicates", "playlist_ids": ["a", "b"]}


def test_steps_saved_without_settings_use_their_tools_default():
    _save(["duplicates", "playlist_diff", "sync"])
    settings_store.put("default:duplicates", [B, C])
    settings_store.put("default:liked_songs_sync", {k: v for k, v in STEPS[0].items() if k != "type"})
    # Playlist Diff has no default, so it's skipped.
    assert app_module._default_cascade_steps("sp") == [{"type": "duplicates", "playlists": [B, C]}, STEPS[0]]


def test_only_known_keys_are_kept():
    assert tool_defaults.validate("cascade", [{**STEPS[1], "extra": 1}]) == [STEPS[1]]


@pytest.mark.parametrize("steps", [
    [],
    ["nope"],
    [{"type": "nope"}],
    [{"type": ["sync"]}],
    [["sync"]],
    [{"type": "sync"}],
    [{"type": "duplicates", "playlists": [A]}],
    [STEPS[1], "duplicates"],
])
def test_a_bad_default_is_refused(steps):
    with pytest.raises(ValueError):
        tool_defaults.validate("cascade", steps)
