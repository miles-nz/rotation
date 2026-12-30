from __future__ import annotations

import pytest
from werkzeug.datastructures import MultiDict

import playlists.duplicates as duplicates
import playlists.not_duplicates as not_duplicates
from conftest import make_track

SECOND = 1000


def release(uri: str, name: str = "Dreams", **fields) -> dict:
    """One release of a song, on its own album unless one's given: titles are
    matched more loosely within an album."""
    return make_track(name, **{"uri": uri, "album": f"Album of {uri}", **fields})


def playlist(playlist_id: str, *tracks: dict) -> dict:
    return {"id": playlist_id, "name": f"Playlist {playlist_id}", "tracks": list(tracks)}


def find(*playlists: dict) -> list[dict]:
    return duplicates.find_duplicates_from_tracks(list(playlists))


def matches(name_1: str, name_2: str, **fields) -> bool:
    """Whether two releases with these titles are reported as the same song."""
    return bool(find(playlist("p", release("1", name_1, **fields), release("2", name_2, **fields))))


def group_uris(groups: list[dict]) -> list[list[str]]:
    return [[r["uri"] for r in group["releases"]] for group in groups]


def copies(group: dict) -> list[tuple[str, str]]:
    return [(r["uri"], o["playlist_id"]) for r in group["releases"] for o in r["occurrences"]]


# --- The same uri more than once ------------------------------------------------


def test_same_uri_in_two_playlists():
    [group] = find(playlist("p", release("1")), playlist("q", release("1")))
    assert group["kind"] == "exact"
    assert copies(group) == [("1", "p"), ("1", "q")]


def test_same_uri_twice_in_one_playlist():
    [group] = find(playlist("p", release("1"), release("1")))
    assert group["kind"] == "exact"
    assert copies(group) == [("1", "p"), ("1", "p")]


def test_a_song_that_appears_once_is_not_reported():
    assert find(playlist("p", release("1", "Dreams"), release("2", "Gypsy"))) == []


# --- The same song on different releases ----------------------------------------


@pytest.mark.parametrize(
    "other",
    [
        "Dreams",
        "DREAMS",
        "Dreams - 2004 Remaster",
        "Dreams - Remastered 2004",
        "Dreams (Remastered)",
        "Dreams [Remastered]",
        "Dreams - Original Mix",
        "Dreams - Bonus Track",
        "Dreams - Bonus Track - 2009 Remaster",
        "Dreams (Remastered) [Bonus Track]",
        "Dreams (feat. Someone)",
        "Dreams (with Someone) - 2004 Remaster",
        "Dreams - 2004 Remaster (feat. Someone)",
        'Dreams - From "The Film"',
    ],
)
def test_titles_that_match(other):
    [group] = find(playlist("p", release("1", "Dreams"), release("2", other)))
    assert group["kind"] == "release"
    assert group_uris([group]) == [["1", "2"]]


@pytest.mark.parametrize(
    "other",
    [
        "Dreams - Live",
        "Dreams (Live)",
        "Dreams - Live at Wembley",
        "Dreams - Acoustic",
        "Dreams - MTV Unplugged",
        "Dreams - Radio Edit",
        "Dreams - Mono",
        "Dreams - 2019 Mix",
        "Dreams - Someone Remix",
        "Dreams (Instrumental)",
        "Dreams - Something Unheard Of",
        "Dreams - Live - 2004 Remaster",
        "Dreams (So Far Away)",
        "Dreamers",
    ],
)
def test_titles_that_do_not_match(other):
    assert not matches("Dreams", other)


@pytest.mark.parametrize("name", ["Live Forever", "Acoustic Dreams", "Remix to Ignition"])
def test_a_title_that_contains_a_version_word_still_matches(name):
    assert matches(name, f"{name} - Remastered")


def test_the_same_version_matches_however_it_is_written():
    assert matches("Dreams - Club Mix", "Dreams (Club Mix)")
    assert matches("Dreams - Club Mix", "Dreams [Club Mix] - 2004 Remaster")
    assert matches("Don't Stop", "Don’t Stop")


def test_brackets_that_do_not_name_a_version_only_count_across_albums():
    assert not matches("The Kill", "The Kill (Bury Me)")
    assert matches("The Kill", "The Kill (Bury Me)", album="One Album")
    assert not matches("The Kill", "The Kill (Instrumental)", album="One Album")


def test_an_album_only_links_titles_by_the_same_artist():
    assert find(
        playlist(
            "p",
            release("1", "Intro", album="Compilation", artists="A"),
            release("2", "Intro (Hello)", album="Compilation", artists="B"),
        )
    ) == []


def test_different_artists_are_not_grouped():
    def grouped(artists_1, artists_2):
        return find(playlist("p", release("1", artists=artists_1), release("2", artists=artists_2))) != []

    assert not grouped("Artist", "Someone Else")
    assert not grouped("Artist", "Artist, Featured Artist")
    assert grouped("Artist", "ARTIST")


@pytest.mark.parametrize("gap, grouped", [(0, True), (2 * SECOND, True), (2 * SECOND + 1, False)])
def test_lengths_have_to_be_within_two_seconds(gap, grouped):
    start = 200 * SECOND
    found = find(playlist("p", release("1", duration_ms=start), release("2", duration_ms=start + gap)))
    assert bool(found) == grouped
    # Whichever comes first.
    found = find(playlist("p", release("1", duration_ms=start + gap), release("2", duration_ms=start)))
    assert bool(found) == grouped


def test_no_two_tracks_in_a_group_are_more_than_two_seconds_apart():
    lengths = [200_000, 201_500, 203_000, 204_500, 206_000]
    tracks = [release(str(ms), duration_ms=ms) for ms in lengths]
    groups = group_uris(find(playlist("p", *tracks)))
    # Each is within two seconds of the next, but they aren't one long chain.
    assert groups == [["200000", "201500"], ["203000", "204500"]]


@pytest.mark.parametrize("fields", [{"is_local": True}, {"duration_ms": None}])
def test_local_files_and_tracks_with_no_length_only_match_by_uri(fields):
    odd = release("odd", **fields)
    assert find(playlist("p", odd, release("1"))) == []
    [group] = find(playlist("p", odd, release("1")), playlist("q", odd))
    assert (group["kind"], group_uris([group])) == ("exact", [["odd"]])


def test_a_song_with_both_kinds_of_duplicate_appears_once():
    [group] = find(playlist("p", release("1"), release("2")), playlist("q", release("1")))
    assert group["kind"] == "release"
    assert copies(group) == [("1", "p"), ("1", "q"), ("2", "p")]


# --- How they're listed ----------------------------------------------------------


def test_a_group_is_headed_by_its_shortest_title():
    [group] = find(playlist("p", release("1", "Dreams - 2004 Remaster"), release("2", "Dreams")))
    assert (group["name"], group["uri"]) == ("Dreams", "2")


def test_releases_and_occurrences_are_listed_by_date_added():
    def added(uri, date):
        return release(uri, added_at=f"{date}T00:00:00Z")

    [group] = find(
        playlist("p", added("1", "2024-05-01"), added("2", "2024-03-01")),
        playlist("q", added("1", "2024-02-01"), added("2", "2024-01-01")),
    )
    assert copies(group) == [("2", "q"), ("2", "p"), ("1", "q"), ("1", "p")]


def test_groups_are_sorted_by_artist_then_name():
    songs = [("b", "Two"), ("A", "Zebra"), ("B", "one"), ("a", "apple")]
    tracks = [release(name, name, artists=artist) for artist, name in songs]
    groups = find(playlist("p", *tracks), playlist("q", *tracks))
    assert [g["name"] for g in groups] == ["apple", "Zebra", "one", "Two"]


# --- "Not a duplicate" -------------------------------------------------------------


def test_a_group_marked_not_a_duplicate_stays_hidden_until_a_new_copy():
    p, q, r = playlist("p", release("1")), playlist("q", release("2")), playlist("r", release("1"))
    not_duplicates.mark(find(p, q, r))

    assert find(p, q, r) == []
    assert find(p, q) == []  # lost a copy
    assert find(p, q, r, playlist("s", release("1"))) != []  # in another playlist
    assert find(p, q, r, playlist("p", release("3"))) != []  # another release


def test_a_mark_only_hides_its_own_group():
    dreams = playlist("p", release("1"), release("2"))
    gypsy = playlist("q", release("3", "Gypsy"), release("4", "Gypsy"))
    not_duplicates.mark(find(dreams))
    assert group_uris(find(dreams, gypsy)) == [["3", "4"]]

    not_duplicates.unmark("1,2")
    assert len(find(dreams, gypsy)) == 2


# --- What the form removes -----------------------------------------------------------


def removals(result: list[dict], shown: list[str], keep: list[str], not_duplicate=()) -> list[tuple[str, str]]:
    form = MultiDict(
        [("shown", v) for v in shown] + [("keep", v) for v in keep] + [("not_duplicate", v) for v in not_duplicate]
    )
    return [(r["playlist_id"], r["uri"]) for r in duplicates.removals_from_form(result, form)]


def test_only_unticked_copies_the_page_listed_are_removed():
    result = find(playlist("p", release("1")), playlist("q", release("1")), playlist("r", release("1")))
    assert removals(result, shown=["p::1", "q::1", "r::1"], keep=["p::1", "r::1"]) == [("q", "1")]
    assert removals(result, shown=["p::1", "q::1"], keep=["p::1", "q::1"]) == []
    # "r::1" is a duplicate, but the page never listed it.
    assert removals(result, shown=["p::1", "q::1"], keep=["p::1"]) == [("q", "1")]


def test_an_empty_form_removes_nothing():
    result = find(playlist("p", release("1")), playlist("q", release("1")))
    assert removals(result, shown=[], keep=[]) == []


def test_copies_that_are_not_in_the_results_are_never_removed():
    result = find(playlist("p", release("1")), playlist("q", release("1")))
    assert removals(result, shown=["p::other", "other::1"], keep=[]) == []


def test_groups_ticked_not_a_duplicate_keep_every_copy():
    result = find(playlist("p", release("1"), release("2"), release("3", "Gypsy"), release("4", "Gypsy")))
    shown = ["p::1", "p::2", "p::3", "p::4"]
    assert removals(result, shown, keep=["p::1", "p::3"], not_duplicate=["1,2"]) == [("p", "4")]


def test_a_track_twice_in_one_playlist_is_removed_once():
    result = find(playlist("p", release("1"), release("1")))
    assert removals(result, shown=["p::1", "p::1"], keep=["p::1"]) == [("p", "1")]
    assert removals(result, shown=["p::1", "p::1"], keep=[]) == [("p", "1")]
    assert removals(result, shown=["p::1", "p::1"], keep=["p::1", "p::1"]) == []
    # The page lists it once, as unticking it removes both copies.
    assert removals(result, shown=["p::1"], keep=[]) == [("p", "1")]
    assert removals(result, shown=["p::1"], keep=["p::1"]) == []
