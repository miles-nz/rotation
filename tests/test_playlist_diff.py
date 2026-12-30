from __future__ import annotations

import json

import pytest
from conftest import make_track
from werkzeug.datastructures import MultiDict

import playlists.diff_snoozes as diff_snoozes
import playlists.playlist_diff as playlist_diff


def playlist(*tracks: dict) -> dict:
    return {"id": "id", "name": "Playlist", "tracks": list(tracks)}


def missing(sources: list[dict], targets: list[dict]) -> list[str]:
    return [t["uri"] for t in playlist_diff.find_missing_from_tracks(sources, targets)]


SONG = make_track("Song", uri="song")
# The same song, released under another uri.
SAME_SONG = make_track(" SONG ", uri="same song", artists="artist ", album=" ALBUM")
# Each has one thing about it that makes it a different song.
DIFFERENT_SONGS = [
    make_track("Song - Live", uri="other"),
    make_track("Song", uri="other", artists="Someone Else"),
    make_track("Song", uri="other", album="Another Album"),
]


# --- What's missing ----------------------------------------------------------------


def test_a_song_in_no_target_is_missing():
    other = make_track("Other")
    assert missing([playlist(SONG, other)], [playlist(other), playlist()]) == ["song"]
    assert missing([playlist(SONG)], []) == ["song"]


def test_a_song_in_any_target_is_not_missing():
    renamed = make_track("Renamed since", uri="song", album="Different")
    for target in (SONG, renamed, SAME_SONG):
        assert missing([playlist(SONG)], [playlist(), playlist(target)]) == []
        assert missing([playlist(SONG)], [playlist(target), playlist()]) == []


@pytest.mark.parametrize("other", DIFFERENT_SONGS)
def test_a_different_song_in_the_target_does_not_count(other):
    assert missing([playlist(SONG)], [playlist(other)]) == ["song"]


def test_a_song_in_several_sources_is_reported_once():
    assert missing([playlist(SONG, SONG), playlist(SONG)], [playlist()]) == ["song"]


def test_results_are_in_reverse_source_order():
    a, b, c, d = (make_track(name, uri=name) for name in "abcd")
    # A repeated song goes by where it first appears.
    assert missing([playlist(a, b), playlist(c, a, d)], [playlist()]) == ["d", "c", "b", "a"]


# --- Snoozes ---------------------------------------------------------------------


@pytest.mark.parametrize("snoozed", [SONG, make_track("Renamed since", uri="song"), SAME_SONG])
def test_snoozed_songs_are_not_reported(snoozed):
    other = make_track("Other", uri="other song")
    assert missing([playlist(SONG, other)], [playlist()]) == ["other song", "song"]
    diff_snoozes.snooze([snoozed])
    assert missing([playlist(SONG, other)], [playlist()]) == ["other song"]


@pytest.mark.parametrize("other", DIFFERENT_SONGS)
def test_snoozing_a_different_song_hides_nothing(other):
    diff_snoozes.snooze([other])
    assert missing([playlist(SONG)], [playlist()]) == ["song"]


def test_an_expired_snooze_hides_nothing():
    def snooze_until(until: str) -> None:
        entry = {"uri": "song", "name": "Song", "artists": "Artist", "album": "Album", "until": until}
        diff_snoozes.SNOOZE_PATH.write_text(json.dumps({"song": entry}))

    snooze_until("2999-01-01T00:00:00Z")
    assert missing([playlist(SONG)], [playlist()]) == []
    snooze_until("2020-01-01T00:00:00Z")
    assert missing([playlist(SONG)], [playlist()]) == ["song"]


# --- The form ----------------------------------------------------------------------

RESULT = {
    "missing": [make_track(name, uri=f"spotify:track:{name}") for name in "abc"],
    "targets": [{"id": "one", "name": "One"}, {"id": "two", "name": "Two"}],
}


def snoozed_names(*form: tuple[str, str]) -> list[str]:
    return [t["name"] for t in playlist_diff.snoozes_from_form(RESULT, MultiDict(form))]


def test_ticked_snoozes():
    assert snoozed_names() == []
    assert snoozed_names(("snooze", "spotify:track:c"), ("snooze", "spotify:track:a")) == ["a", "c"]
    assert snoozed_names(("snooze", "spotify:track:not in the results")) == []


@pytest.mark.parametrize("field", ["add", "add_0"])  # Cascade's are numbered
def test_a_song_being_added_is_not_snoozed(field):
    snoozes = [("snooze", "spotify:track:a"), ("snooze", "spotify:track:b")]
    assert snoozed_names(*snoozes, (field, "spotify:track:a::one")) == ["b"]
    assert snoozed_names(*snoozes, (field, "")) == ["a", "b"]  # "don't add"


def test_ticked_additions():
    form = MultiDict(
        [
            ("add", "spotify:track:a::one"),
            ("add", "spotify:track:a::two"),
            ("add_1", "spotify:track:b::two"),
            ("add_2", ""),
            ("add", "spotify:track:not in the results::one"),
            ("add", "spotify:track:c::not a target"),
            ("snooze", "spotify:track:c"),
        ]
    )
    assert playlist_diff.additions_from_form(RESULT, form) == [
        {"playlist_id": "one", "uri": "spotify:track:a"},
        {"playlist_id": "two", "uri": "spotify:track:a"},
        {"playlist_id": "two", "uri": "spotify:track:b"},
    ]
