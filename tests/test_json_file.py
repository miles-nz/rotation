"""The saved lists survive an interrupted save and a file that can't be read."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import core.json_file as json_file
import lastfm.find_more_hidden as find_more_hidden
import playlists.diff_snoozes as diff_snoozes
import playlists.filter_ignores as filter_ignores
import playlists.kept_versions as kept_versions
import playlists.not_duplicates as not_duplicates
import playlists.ranking_dismissals as ranking_dismissals
import playlists.removal_history as removal_history

LATER = "2999-01-01T00:00:00Z"
SAVED_LISTS = [
    (removal_history.HISTORY_PATH, removal_history._save, [{"id": "1"}]),
    (diff_snoozes.SNOOZE_PATH, diff_snoozes._save, {"a": {"until": LATER}}),
    (not_duplicates.NOT_DUPLICATES_PATH, not_duplicates._save, {"a": {}}),
    (filter_ignores.FILTER_IGNORES_PATH, filter_ignores._save, {"a": {}}),
    (ranking_dismissals.DISMISSALS_PATH, ranking_dismissals._save, {"a": {}}),
    (kept_versions.KEPT_VERSIONS_PATH, kept_versions._save, {"a": {}}),
    (find_more_hidden.HIDDEN_PATH, find_more_hidden._write, {"snoozes": {}, "blocked": {"a": {}}}),
]
each_list = pytest.mark.parametrize("path, save, data", SAVED_LISTS, ids=[path.stem for path, _, _ in SAVED_LISTS])


@each_list
def test_an_interrupted_save_keeps_the_last_version(path, save, data, monkeypatch):
    save(data)
    write_text = Path.write_text

    def interrupted(self, text, *args, **kwargs):
        write_text(self, text[: len(text) // 2])
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "write_text", interrupted)
    with pytest.raises(KeyboardInterrupt):
        save(type(data)())
    assert json.loads(path.read_text()) == data


@each_list
@pytest.mark.parametrize("contents", ['{"cut off', '"not a list"'])
def test_an_unreadable_file_is_kept_when_something_new_is_saved(path, save, data, contents):
    path.write_text(contents)
    assert json_file.read(path, type(data)) == type(data)()
    assert path.read_text() == contents  # reading alone changes nothing
    save(data)
    assert json.loads(path.read_text()) == data
    assert path.with_name(path.name + ".unreadable").read_text() == contents
    assert not path.with_name(path.name + ".tmp").exists()
