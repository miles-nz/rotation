from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import lastfm.album_switches as album_switches
import lastfm.find_more_hidden as find_more_hidden
import lastfm.find_more_like_this as find_more_like_this
import lastfm.most_played as most_played
import lastfm.resolve_cache as resolve_cache
import lastfm.scrobble_fixes as scrobble_fixes
import lastfm.scrobble_history as scrobble_history

# --- Names ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "a, b",
    [
        ("Beyoncé", "Beyonce"),
        ("Track (X Remix)", "Track - X Remix"),
        ("Can't Stop", "Cant Stop"),
        ("Can’t Stop", "Can't Stop"),
        ("Guns N' Roses", "Guns N Roses"),
        ("Rock 'n' Roll", "Rock n Roll"),
        ("AC/DC", "ac dc"),
        ("  Spaced   Out ", "spaced out"),
    ],
)
def test_names_that_normalise_the_same(a, b):
    assert most_played._normalize_name(a) == most_played._normalize_name(b)


def test_names_that_normalise_differently():
    assert most_played._normalize_name("Track - X Remix") != most_played._normalize_name("Track")
    assert most_played._normalize_name("One Two") != most_played._normalize_name("OneTwo")


@pytest.mark.parametrize(
    "query, found, expected",
    [
        ("Can't Stop", "Cant Stop", True),
        ("Dreams", "Dreams - 2004 Remaster", True),  # either within the other
        ("Dreams (Live at Home)", "Dreams", True),
        ("Dreams", "Gypsy", False),
        ("", "Dreams", False),
        ("Dreams", "", False),
        ("???", "Dreams", False),  # nothing left to compare
    ],
)
def test_names_plausibly_match(query, found, expected):
    assert most_played._names_plausibly_match(query, found) == expected


def test_other_tools_that_share_the_name_matching():
    assert find_more_like_this.artist_key("Destiny's Child") == find_more_like_this.artist_key("Destinys Child")
    assert find_more_like_this._title_key("Can't Stop - Live") == find_more_like_this._title_key("Cant Stop")
    assert scrobble_fixes._song_key("Can’t Stop - Single Version") == scrobble_fixes._song_key("Cant Stop")
    assert scrobble_fixes._song_key("Can't Stop - X Remix") != scrobble_fixes._song_key("Can't Stop")
    assert scrobble_fixes._release_key("Can't Stop - Single") == scrobble_fixes._release_key("Cant Stop")


def test_artists_blocked_under_an_older_key_stay_blocked():
    find_more_hidden.block([{"key": "destiny s child", "name": "Destiny's Child"}])
    assert find_more_like_this.artist_key("Destinys Child") in find_more_like_this._blocked_artists()


# --- Remembering what wasn't found -------------------------------------------------


def resolve(cache: dict, result: dict | Exception | None) -> tuple[dict, int]:
    """Looks "song" up, with Spotify answering result, or failing. Returns what it's
    taken to be and how many searches that took."""
    searches = []

    def search(sp, item):
        searches.append(item)
        if isinstance(result, Exception):
            raise result
        return result

    [(_, resolved)] = most_played._resolve_generic(
        None, [{"name": "song"}], cache, key_fn=lambda item: item["name"], search_fn=search, cancel_check=None
    )
    return resolved, len(searches)


FOUND = {"found": True, "name": "Song"}


def test_a_song_is_only_looked_up_once():
    cache: dict = {}
    assert resolve(cache, FOUND) == (FOUND, 1)
    assert resolve(cache, None) == (FOUND, 0)

    cache = {}
    assert resolve(cache, None)[1] == 1
    resolved, searches = resolve(cache, FOUND)
    assert (resolved["found"], searches) == (False, 0)


def test_songs_not_found_by_the_old_matching_are_tried_once_more():
    cache = {"song": {"found": False, "tags": ["rock"]}}
    assert resolve(cache, FOUND) == (FOUND, 1)

    cache = {"song": {"found": False, "tags": ["rock"]}}
    resolved, searches = resolve(cache, None)
    assert (resolved["found"], resolved["tags"], searches) == (False, ["rock"], 1)
    assert resolve(cache, FOUND)[1] == 0


def test_a_failed_search_is_tried_again_next_time():
    cache: dict = {}
    assert resolve(cache, ConnectionError()) == ({"found": False}, 1)
    assert cache == {}
    assert resolve(cache, FOUND) == (FOUND, 1)


def test_a_failed_search_leaves_an_older_result_as_it_was():
    cache = {"song": {"found": False, "tags": ["rock"]}}
    assert resolve(cache, ConnectionError()) == ({"found": False, "tags": ["rock"]}, 1)
    assert cache == {"song": {"found": False, "tags": ["rock"]}}
    assert resolve(cache, FOUND) == (FOUND, 1)


class FakeSearch:
    """Spotify's album search: fails, or finds nothing."""

    def __init__(self) -> None:
        self.fails = True
        self.searches = 0

    def search(self, **kwargs) -> dict:
        self.searches += 1
        if self.fails:
            raise ConnectionError()
        return {"albums": {"items": []}}


def check_only_real_answers_are_saved(scan, searches_per_scan: int) -> None:
    sp = FakeSearch()
    scan(sp)
    assert sp.searches == searches_per_scan
    assert resolve_cache.load("album") == {}

    sp.fails = False
    scan(sp)
    assert sp.searches == searches_per_scan * 2
    scan(sp)
    assert sp.searches == searches_per_scan * 2

    # Saved by the old matching, so looked up once more.
    resolve_cache.save("album", {key: {"found": False} for key in resolve_cache.load("album")})
    scan(sp)
    scan(sp)
    assert sp.searches == searches_per_scan * 3


def test_recent_albums_only_save_real_answers(monkeypatch):
    def recent_tracks(limit, page):
        return ([{"artist": "Artist", "name": "Song", "album": "Album"}] if page == 1 else []), {}

    monkeypatch.setattr(most_played.lastfm_client_module, "get_recent_tracks", recent_tracks)
    check_only_real_answers_are_saved(most_played.find_recent_released_albums, 1)


def test_album_switches_only_save_real_answers(monkeypatch):
    plays = [("Single", 1), ("Album", 2), ("Album", 3)]
    monkeypatch.setattr(scrobble_history, "sync", lambda cancel_check=None: None)
    monkeypatch.setattr(
        scrobble_history,
        "scrobbles_between",
        lambda start, end: [{"timestamp": t, "artist": "Artist", "name": "Song", "album": a} for a, t in plays],
    )
    check_only_real_answers_are_saved(lambda sp: album_switches.find_switched_albums(sp, "all"), 2)


# --- Criteria -------------------------------------------------------------------


def matches(item: dict, field: str, operator: str, value: str, value2: str | None = None) -> bool:
    return most_played.matches_criterion(item, field, operator, value, value2)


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
        ("between", "2020", "2018", True),
        ("between", "2021", "2022", False),
    ],
)
def test_release_year(operator, value, value2, expected):
    assert matches({"release_year": 2020}, "release_year", operator, value, value2) == expected


@pytest.mark.parametrize("field", ["first_scrobbled", "last_scrobbled"])
def test_first_and_last_scrobbled(field):
    midnight = int(datetime(2024, 5, 10, tzinfo=timezone.utc).timestamp())
    assert matches({field: midnight - 1}, field, "before", "2024-05-10")
    assert not matches({field: midnight}, field, "before", "2024-05-10")
    assert matches({field: midnight + 1}, field, "after", "2024-05-10")
    assert not matches({field: midnight}, field, "after", "2024-05-10")


@pytest.mark.parametrize("field", ["popularity", "playcount", "followers"])
def test_at_least_and_at_most(field):
    assert matches({field: 50}, field, "at_least", "50")
    assert not matches({field: 50}, field, "at_least", "51")
    assert matches({field: 50}, field, "at_most", "50")
    assert not matches({field: 50}, field, "at_most", "49")
    assert matches({field: 0}, field, "at_most", "49")


def test_explicit():
    assert matches({"explicit": True}, "explicit", "is", "yes")
    assert not matches({"explicit": True}, "explicit", "is", "no")
    assert matches({"explicit": False}, "explicit", "is", "no")


def test_contains_ignores_case():
    assert matches({"genres": ["Soft Rock", "pop"]}, "genre", "contains", "ROCK")
    assert not matches({"genres": ["Soft Rock", "pop"]}, "genre", "contains", "jazz")
    assert matches({"artists": "Fleetwood Mac"}, "artist", "contains", "fleet")
    assert not matches({"artists": "Fleetwood Mac"}, "artist", "contains", "dreams")
    for field in ("artist_name", "track_name", "album_name"):
        assert matches({"name": "Dreams"}, field, "contains", "DREAM")
        assert not matches({"name": "Dreams"}, field, "contains", "gypsy")


@pytest.mark.parametrize(
    "field, operator, value",
    [
        ("release_year", "after", "1900"),
        ("first_scrobbled", "before", "2100-01-01"),
        ("last_scrobbled", "after", "1980-01-01"),
        ("popularity", "at_most", "100"),
        ("playcount", "at_most", "100"),
        ("followers", "at_most", "100"),
        ("explicit", "is", "no"),
        ("genre", "contains", "rock"),
        ("artist", "contains", "a"),
        ("track_name", "contains", "a"),
        ("colour", "is", "red"),  # not a field at all
    ],
)
def test_missing_values_and_unknown_fields_never_match(field, operator, value):
    assert not matches({}, field, operator, value)
    assert not matches({field: None, "genres": None, "artists": None, "name": None}, field, operator, value)


def test_every_criterion_has_to_match():
    item = {"name": "Dreams", "playcount": 50}
    name = {"field": "track_name", "operator": "contains", "value": "dreams"}
    plays, too_many = ({"field": "playcount", "operator": "at_least", "value": v} for v in ("50", "51"))
    assert most_played.matches_all_criteria(item, [name, plays])
    assert not most_played.matches_all_criteria(item, [name, too_many])
    assert most_played.matches_all_criteria(item, [])


def test_release_date_within():
    def within(days_ago: int) -> bool:
        released = datetime.now(timezone.utc) - timedelta(days=days_ago)
        return most_played._release_date_within(released.strftime("%Y-%m-%d"), 30)

    assert within(0) and within(30)
    assert not within(31)
    assert not within(-1)
    this_year = datetime.now(timezone.utc).strftime("%Y")
    for vague in (this_year, datetime.now(timezone.utc).strftime("%Y-%m"), "", None):
        assert not most_played._release_date_within(vague, 400)
