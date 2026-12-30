from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import core.local_year as local_year
import lastfm.forgotten_favourites as forgotten_favourites
import playlists.playlist_filter as playlist_filter
from conftest import make_track


def matches(track: dict, field: str, operator: str, value: str = "", value2: str | None = None) -> bool:
    return playlist_filter.matches_criterion(track, field, operator, value, value2)


def ago(**delta) -> str:
    """The date added of a track added this long ago."""
    return (datetime.now(timezone.utc) - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Criteria -----------------------------------------------------------------


@pytest.mark.parametrize(
    "operator, value, value2, expected",
    [
        ("is", "2024-05-10", None, True),
        ("is", "2024-05-09", None, False),
        ("before", "2024-05-11", None, True),
        ("before", "2024-05-10", None, False),
        ("after", "2024-05-09", None, True),
        ("after", "2024-05-10", None, False),
        ("between", "2024-05-10", "2024-06-01", True),
        ("between", "2024-05-01", "2024-05-10", True),
        ("between", "2024-06-01", "2024-05-01", True),  # the later date first
        ("between", "2024-05-11", "2024-06-01", False),
    ],
)
def test_added_date(operator, value, value2, expected):
    track = make_track(added_at="2024-05-10T23:59:59Z")
    assert matches(track, "added_date", operator, value, value2) == expected


@pytest.mark.parametrize("number, unit, days", [("10", "days", 10), ("2", "weeks", 14), ("3", "months", 90)])
def test_added_date_within_last_and_older_than(number, unit, days):
    newer = make_track(added_at=ago(days=days, minutes=-5))
    older = make_track(added_at=ago(days=days, minutes=5))
    assert matches(newer, "added_date", "within_last", number, unit)
    assert not matches(older, "added_date", "within_last", number, unit)
    assert not matches(newer, "added_date", "older_than", number, unit)
    assert matches(older, "added_date", "older_than", number, unit)


@pytest.mark.parametrize(
    "operator, value, value2, expected",
    [
        ("is", "2020", None, True),
        ("is", "2021", None, False),
        ("before", "2021", None, True),
        ("before", "2020", None, False),
        ("after", "2019", None, True),
        ("after", "2020", None, False),
        ("between", "2020", "2022", True),
        ("between", "2018", "2020", True),
        ("between", "2022", "2018", True),
        ("between", "2021", "2022", False),
    ],
)
def test_release_year(operator, value, value2, expected):
    assert matches(make_track(release_year=2020), "release_year", operator, value, value2) == expected


def test_release_year_is_this_year(monkeypatch):
    monkeypatch.setattr(playlist_filter, "current_year", lambda: 2031)
    assert matches(make_track(release_year=2031), "release_year", "is_this_year")
    assert not matches(make_track(release_year=2030), "release_year", "is_this_year")


def test_this_year_goes_by_the_saved_time_zone():
    new_year_in_auckland = datetime(2025, 12, 31, 11, tzinfo=timezone.utc)
    local_year.save_offset(13 * 60)
    assert local_year.current_year(new_year_in_auckland) == 2026
    assert local_year.current_year(new_year_in_auckland - timedelta(seconds=1)) == 2025
    local_year.save_offset(0)
    assert local_year.current_year(new_year_in_auckland) == 2025


@pytest.mark.parametrize(
    "field, track, limit, over, under",
    [
        ("popularity", make_track(popularity=50), "50", "51", "49"),
        ("duration", make_track(duration_ms=200_000), "200", "201", "199"),  # in seconds
    ],
)
def test_at_least_and_at_most(field, track, limit, over, under):
    assert matches(track, field, "at_least", limit)
    assert matches(track, field, "at_least", under)
    assert not matches(track, field, "at_least", over)
    assert matches(track, field, "at_most", limit)
    assert matches(track, field, "at_most", over)
    assert not matches(track, field, "at_most", under)


def test_duration_counts_part_seconds():
    assert not matches(make_track(duration_ms=200_500), "duration", "at_most", "200")
    assert not matches(make_track(duration_ms=199_500), "duration", "at_least", "200")


def test_a_popularity_of_zero_is_a_real_value():
    assert matches(make_track(popularity=0), "popularity", "at_most", "10")


@pytest.mark.parametrize("explicit", [True, False])
def test_explicit(explicit):
    track = make_track(explicit=explicit)
    assert matches(track, "explicit", "is", "yes") == explicit
    assert matches(track, "explicit", "is", "no") == (not explicit)


def test_contains_ignores_case():
    track = make_track("Dreams", artists="Fleetwood Mac, Someone", genres=["Soft Rock", "pop"])
    assert matches(track, "artist", "contains", "fleetwood")
    assert matches(track, "artist", "contains", "SOMEONE")
    assert not matches(track, "artist", "contains", "dreams")
    assert matches(track, "track_name", "contains", "REAM")
    assert not matches(track, "track_name", "contains", "fleetwood")
    assert matches(track, "genre", "contains", "ROCK")
    assert not matches(track, "genre", "contains", "jazz")
    # One genre has to contain it, not the list as a whole.
    assert not matches(track, "genre", "contains", "rock pop")


ANY_VALUE = [
    ("added_date", "before", "2100-01-01"),
    ("added_date", "after", "1900-01-01"),
    ("release_year", "before", "2100"),
    ("release_year", "after", "1900"),
    ("popularity", "at_least", "0"),
    ("popularity", "at_most", "100"),
    ("duration", "at_least", "0"),
    ("duration", "at_most", "9999"),
]
TRACK_KEYS = {"added_date": "added_at", "duration": "duration_ms"}


@pytest.mark.parametrize("field, operator, value", ANY_VALUE)
def test_missing_values_never_match(field, operator, value):
    assert matches(make_track(), field, operator, value)
    assert not matches(make_track(**{TRACK_KEYS.get(field, field): None}), field, operator, value)


def test_other_missing_values_never_match():
    for operator in ("within_last", "older_than"):
        assert not matches(make_track(added_at=None), "added_date", operator, "1", "days")
        assert not matches(make_track(added_at="not a date"), "added_date", operator, "1", "days")
    assert not matches(make_track(release_year=None), "release_year", "is_this_year")
    assert not matches(make_track(), "genre", "contains", "rock")  # genres never looked up
    assert not matches(make_track(genres=[]), "genre", "contains", "rock")


def test_an_unknown_field_never_matches():
    assert not matches(make_track(), "colour", "is", "red")
    assert not matches(make_track(is_local=True), "colour", "is", "red")


def test_local_files_always_pass_the_spotify_only_criteria():
    local = make_track(is_local=True, release_year=None, popularity=None, explicit=False)
    assert matches(local, "popularity", "at_least", "100")
    assert matches(local, "release_year", "is", "1900")
    assert matches(local, "release_year", "is_this_year")
    assert matches(local, "explicit", "is", "yes")
    assert matches(local, "genre", "contains", "rock")


def test_local_files_are_judged_normally_on_the_rest():
    local = make_track("Demo", is_local=True, artists="Me", duration_ms=100_000, added_at="2024-05-10T00:00:00Z")
    for field, operator, right, wrong in [
        ("artist", "contains", "me", "you"),
        ("track_name", "contains", "demo", "song"),
        ("duration", "at_least", "100", "101"),
        ("added_date", "is", "2024-05-10", "2024-05-11"),
    ]:
        assert matches(local, field, operator, right)
        assert not matches(local, field, operator, wrong)


def test_every_operator_on_offer_works():
    """Each one the page offers matches some track, so none falls through."""
    tracks = [
        make_track(added_at=ago(days=days), release_year=year, popularity=50, duration_ms=200_000, genres=["rock"])
        for days, year in [(1, local_year.current_year()), (3650, 2000)]
    ]
    today, long_ago = ago(days=1)[:10], "2001-01-01"
    values = {
        ("added_date", "within_last"): ("7", "days"),
        ("added_date", "older_than"): ("7", "days"),
        ("added_date", "is"): (today, None),
        ("added_date", "before"): (today, None),
        ("added_date", "after"): (long_ago, None),
        ("added_date", "between"): (long_ago, today),
        ("release_year", "is"): ("2000", None),
        ("release_year", "is_this_year"): ("", None),
        ("release_year", "before"): ("2001", None),
        ("release_year", "after"): ("1999", None),
        ("release_year", "between"): ("1999", "2001"),
        ("popularity", "at_least"): ("50", None),
        ("popularity", "at_most"): ("50", None),
        ("duration", "at_least"): ("200", None),
        ("duration", "at_most"): ("200", None),
        ("explicit", "is"): ("no", None),
        ("artist", "contains"): ("artist", None),
        ("track_name", "contains"): ("song", None),
        ("genre", "contains"): ("rock", None),
    }
    offered = {(field, op) for field, ops in playlist_filter.FIELD_OPERATORS.items() for op in ops}
    assert offered == set(values)
    for (field, operator), (value, value2) in values.items():
        assert any(matches(t, field, operator, value, value2) for t in tracks), (field, operator)


# --- Finding matches ------------------------------------------------------------


def criterion(field: str, operator: str, value: str) -> dict:
    return {"field": field, "operator": operator, "value": value}


def test_every_criterion_has_to_match():
    track = make_track("Dreams", release_year=2020)
    right_name, right_year = criterion("track_name", "contains", "dreams"), criterion("release_year", "is", "2020")
    wrong_year = criterion("release_year", "is", "1999")
    assert playlist_filter.matches_all_criteria(track, [right_name, right_year])
    assert not playlist_filter.matches_all_criteria(track, [right_name, wrong_year])
    assert not playlist_filter.matches_all_criteria(track, [wrong_year, right_name])
    assert playlist_filter.matches_all_criteria(track, [])


def test_find_matches_lists_each_track_once_in_playlist_order():
    def playlist(names: str) -> dict:
        return {"id": names, "name": names, "tracks": [make_track(n, explicit=n.isupper()) for n in names.split()]}

    found = playlist_filter.find_matches_from_tracks(
        [playlist("c A a c b"), playlist("d b B a e")], [criterion("explicit", "is", "no")]
    )
    assert [t["name"] for t in found] == ["c", "a", "b", "d", "e"]


def test_find_matches_keeps_what_the_results_page_shows():
    source = {"id": "p", "name": "P", "tracks": [make_track("Dreams", genres=["rock"]), make_track("Gypsy")]}
    dreams, gypsy = playlist_filter.find_matches_from_tracks([source], [])
    assert dreams == {
        "uri": "spotify:track:Dreams",
        "name": "Dreams",
        "artists": "Artist",
        "duration_ms": 200_000,
        "genres": ["rock"],
    }
    assert gypsy["genres"] is None


# --- Similar versions -------------------------------------------------------------


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Dreams", "dreams"),
        ("  Dreams  ", "dreams"),
        ("Dreams (Single Version)", "dreams"),
        ("Dreams [Live]", "dreams"),
        ("Dreams - Remastered 2011", "dreams"),
        ("Song (Remastered) [Bonus Track]", "song"),
        ("Song - Remastered (Live)", "song"),
        # Not suffixes:
        ("(Sittin' On) The Dock of the Bay", "(sittin' on) the dock of the bay"),
        ("Anti-Hero", "anti-hero"),
        ("Dreams (Live) Tonight", "dreams (live) tonight"),
    ],
)
def test_normalize_title(title, expected):
    """Used by Find More Like This, where every version counts as the song."""
    assert playlist_filter._normalize_title(title) == expected


def test_find_similar_versions():
    match = make_track("Dreams", artists="Fleetwood Mac")
    remaster = make_track("Dreams - 2004 Remaster", artists="fleetwood mac, Someone")
    single = make_track("DREAMS (Bonus Track)", artists="Fleetwood Mac")
    destination = [
        match,
        remaster,
        make_track("Dreams (Remastered)", artists="Someone, Fleetwood Mac"),
        make_track("Gypsy", artists="Fleetwood Mac"),
        single,
    ]
    no_hits = make_track("Landslide", artists="Fleetwood Mac")
    only_itself = make_track("Gypsy", artists="Fleetwood Mac")

    found = playlist_filter.find_similar_versions([match, no_hits, only_itself], destination)
    assert found == {match["uri"]: [remaster, single]}


def similar(name: str, other: str) -> bool:
    """Whether Playlist Filter and Forgotten Favourites take these for the same
    song. They have to agree."""
    a, b = make_track(name, uri="a"), make_track(other, uri="b")
    in_filter = bool(playlist_filter.find_similar_versions([a], [b]))
    in_favourites = len({forgotten_favourites._signature(t["artists"], t["name"]) for t in (a, b)}) == 1
    assert in_filter == in_favourites
    return in_filter


def test_live_versions_edits_and_remixes_are_different_songs():
    studio = "Song - Remastered 2011"
    assert similar("Song", studio)
    for other in ("Song (Live)", "Song - Live", "Song (Live) - Remastered 2011", "Song - Radio Edit", "Song - X Remix"):
        assert not similar(other, studio), other
    assert similar("Song - Live", "Song (Live) - Remastered 2011")


def test_titles_entirely_in_brackets_are_not_all_the_same_song():
    assert not similar("(Intro)", "[Outro]")
    assert similar("(Intro)", "[Intro]")
