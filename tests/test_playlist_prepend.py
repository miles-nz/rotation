from __future__ import annotations

from conftest import make_track

import playlists.playlist_prepend as playlist_prepend


def prependable(source: list[dict], destination: list[dict]) -> dict[str, list[str]]:
    result = playlist_prepend.find_prependable_from_tracks(source, destination)
    return {group: [t["name"] for t in tracks] for group, tracks in result.items()}


def test_songs_are_split_into_new_already_there_and_local():
    new_1, there, local, new_2 = (make_track(name, is_local=name == "local") for name in ("z", "there", "local", "a"))
    assert prependable([new_1, there, local, new_2], [make_track("Other"), there]) == {
        "to_add": ["z", "a"],  # in source order
        "duplicates": ["there"],
        "local_skipped": ["local"],
    }


def test_repeated_songs_are_only_considered_once():
    songs = [make_track("new"), make_track("there"), make_track("local", is_local=True)]
    assert prependable(songs + songs, [make_track("there")]) == {
        "to_add": ["new"],
        "duplicates": ["there"],
        "local_skipped": ["local"],
    }


def test_a_local_file_already_there_is_a_duplicate():
    local = make_track("local", is_local=True)
    assert prependable([local], [local]) == {"to_add": [], "duplicates": ["local"], "local_skipped": []}


def test_the_same_title_under_another_uri_is_added():
    assert prependable([make_track("Song")], [make_track("Song", uri="another")])["to_add"] == ["Song"]


def test_empty_playlists():
    assert prependable([], [make_track()]) == {"to_add": [], "duplicates": [], "local_skipped": []}
    assert prependable([make_track()], [])["to_add"] == ["Song"]
