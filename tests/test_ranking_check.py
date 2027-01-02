"""Ranking Check: which songs it flags, why, and where it suggests moving them."""

from __future__ import annotations

import copy
import itertools
import random
from datetime import datetime, timedelta, timezone

import pytest

import core.local_year as local_year
import playlists.ranking_check as ranking_check
from conftest import make_track

NOW = datetime(2024, 12, 1, 12, tzinfo=timezone.utc)
NAMES = ["One", "Two", "Three", "Four"]


@pytest.fixture(autouse=True)
def utc():
    local_year.save_offset(0)


def days_ago(days: float) -> int:
    return int((NOW - timedelta(days=days)).timestamp())


def song(key: str, added: float = 1000, **fields) -> dict:
    """A song added to its playlist this many days ago."""
    added_at = (NOW - timedelta(days=added)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return make_track(**{"name": key, "uri": key, "added_at": added_at, **fields})


def songs(text: str) -> list[dict]:
    return [song(name) for name in text.split()]


def new(plays: int, first: float = 100) -> list[float]:
    """Plays of a song first heard this many days ago, as days ago."""
    return [first] * plays


def older(plays: int) -> list[float]:
    """Plays this year of a song first heard long before it."""
    return [2000] + [100] * plays


def check(tiers: list, year=(), plays: dict | None = None, period="year", only_added=False, dismissed=None) -> dict:
    """Runs the checks. Playlists are lists of songs, or names as "a b c".
    plays: how many days ago each song was played, by name."""
    tracks = [songs(t) if isinstance(t, str) else list(t) for t in [*tiers, year]]
    return ranking_check.find_inconsistencies_from_tracks(
        [{"id": name.lower(), "name": name, "tracks": t} for name, t in zip(NAMES, tracks[:-1])],
        {"name": "2024", "tracks": tracks[-1]},
        [{"artist": "Artist", "name": name, "times": [days_ago(d) for d in days]} for name, days in (plays or {}).items()],
        period,
        only_added,
        dismissed or {},
        NOW,
    )


def flags(result: dict, kind: str) -> dict[str, dict]:
    """Each flagged song's flag from one check."""
    return {r["key"]: f for r in result["results"] for f in r["flags"] if f["check"] == kind}


def found(result: dict, key: str) -> dict:
    [match] = [r for r in result["results"] if r["key"] == key]
    return match


def moves(result: dict, key: str) -> list[str]:
    return [m["label"] for m in found(result, key)["moves"]]


# --- Yearly order vs ranking playlists ----------------------------------------------


def test_nothing_is_flagged_when_the_orders_agree():
    result = check(["a b", "c d", "e f"], "a b c d e f")
    assert result["results"] == []
    assert result["year_sections"] == [
        {"tier": 0, "name": "One", "start": 1, "end": 2},
        {"tier": 1, "name": "Two", "start": 3, "end": 4},
        {"tier": 2, "name": "Three", "start": 5, "end": 6},
    ]


def test_a_song_among_another_rankings_songs_is_flagged():
    result = check(["a b c", "d e f", "x y z"], "a x b c d e f y z")
    assert list(flags(result, "year_order")) == ["x"]
    x = found(result, "x")
    assert x["flags"][0]["text"] == "At #2 in 2024 - 6 places above where the Three section starts (#8)"
    assert x["flags"][0]["chart"] == {"type": "strip", "position": 2}
    assert moves(result, "x") == ["Move to One"]
    assert x["reorder"] == ["To keep it in Three, it fits around #8–9 in 2024 (currently #2)"]


def test_a_song_too_low_is_flagged():
    result = check(["a b x", "c d e"], "a b c d x e")
    assert found(result, "x")["flags"][0]["text"] == "At #5 in 2024 - 3 places below where the One section ends (#2)"
    assert moves(result, "x") == ["Move to Two"]


def test_a_song_whose_ranking_has_no_section():
    x = found(check(["a b c", "x"], "a x b c"), "x")
    assert x["flags"][0]["text"] == "At #2 in 2024, it sits among One songs - no Two songs are ranked there"
    assert x["reorder"] == []


@pytest.mark.parametrize("depth, points", [(4, 1), (5, 2), (14, 2), (15, 3)])
@pytest.mark.parametrize("above", [True, False])
def test_points_for_how_far_from_its_section_it_is(depth, points, above):
    first, second = ([f"{letter}{n}" for n in range(50)] for letter in "ab")
    if above:
        year = first[:51 - depth] + ["b0"] + first[51 - depth:] + second[1:]
    else:
        year = first[1:] + second[:depth - 1] + ["a0"] + second[depth - 1:]
    result = check([" ".join(first), " ".join(second)], " ".join(year))
    assert {key: f["points"] for key, f in flags(result, "year_order").items()} == {"b0" if above else "a0": points}


def test_points_for_how_many_rankings_off_it_is():
    result = check(["a b c", "x", "y"], "a x b y c")
    assert {key: f["points"] for key, f in flags(result, "year_order").items()} == {"x": 1, "y": 2}


def test_a_song_in_no_ranking_gets_a_suggestion():
    result = check(["a b", "c d"], "a b c x d")
    x = found(result, "x")
    assert x["flags"][0]["text"] == "Not in a ranking playlist. At #4 in 2024, it sits among Two songs"
    assert (x["tiers"], x["score"], moves(result, "x")) == ([], 1, ["Add to Two"])


def test_newly_added_songs_at_the_bottom_are_left_out():
    def year(*added: float) -> list[dict]:
        return [*songs("a b c d e f g"), *(song(f"n{i}", added=days) for i, days in enumerate(added))]

    tiers = ["a b c d n0 n1", "e f g n2"]
    plays = {name: new(1) for name in "abcdefg"} | {"n1": new(9)}
    result = check(tiers, year(30, 1, 29), plays)
    assert (result["unranked_count"], result["year_length"], result["results"]) == (3, 7, [])
    assert not result["year_check_enabled"]  # only 7 left to judge

    # Only the run at the very bottom: an older song ends it.
    result = check(tiers, year(1, 31, 1), plays)
    assert (result["unranked_count"], result["year_length"]) == (1, 9)
    assert set(flags(result, "year_order")) == {"n0", "n1"}
    assert "n1" in flags(result, "year_plays")
    assert check(tiers, year(1, 1, 31), plays)["unranked_count"] == 0


# --- Matching plays to songs --------------------------------------------------------


def plays_counted(tracks: list[dict], played: dict[str, list[float]]) -> dict[str, int]:
    """Songs in two rankings are always flagged, so their plays can be seen."""
    return {r["key"]: r["plays"] for r in check([tracks, tracks], (), played)["results"]}


def test_plays_go_to_the_exact_name_first():
    tracks = [song("original", name="Dreams"), song("remix", name="Dreams - X Remix")]
    assert plays_counted(tracks, {"DREAMS": [1], "Dreams - X  Remix": [1, 2]}) == {"original": 1, "remix": 2}
    exact = [song("plain", name="Dreams"), song("mix", name="Dreams - Original Mix", duration_ms=400_000)]
    assert plays_counted(exact, {"DREAMS  - original mix": [1]}) == {"plain": 0, "mix": 1}


def test_plays_of_the_same_recording_count_when_only_one_song_fits():
    assert plays_counted([song("a", name="Dreams")], {"Dreams - 2011 Remaster": [1]}) == {"a": 1}
    assert plays_counted([song("a", name="Dreams")], {"Dreams - X Remix": [1], "Gypsy": [1]}) == {"a": 0}
    two = [
        song("a", name="Dreams - 2011 Remaster"),
        song("b", name="Dreams - Original Mix", duration_ms=400_000),
    ]
    assert plays_counted(two, {"Dreams": [1]}) == {"a": 0, "b": 0}


def test_releases_of_one_song_are_one_result():
    album, single = song("album", name="Dreams"), song("single", name="Dreams", album="Single")
    result = check([[single], [album]], [album], {"Dreams": [1, 2]})
    [r] = result["results"]
    assert (r["key"], r["plays"], r["year_position"]) == ("single", 2, 1)
    assert r["tier_uris"] == {0: ["single"], 1: ["album"]}
    assert r["track"]["uri"] == "single"


def test_a_song_goes_by_when_it_was_first_added_to_its_ranking():
    """Two releases of it are in One, and it's in the yearly playlist too."""
    early, late = song("early", name="Dreams", added=900), song("late", name="Dreams", album="Single", added=10)
    for ranking in ([early, late], [late, early]):
        [r] = check([ranking, [early]], [song("early", name="Dreams", added=500)])["results"]
        assert r["tiers"][0]["added"] == "2022-06-15"
        assert r["track"]["added_at"] == ranking[0]["added_at"]  # the ranking's copy of it


# --- Plays: what each ranking is compared on ----------------------------------------


def scale(result: dict) -> dict[str, int]:
    return {s["name"]: s["plays"] for s in result["plays_scale"]}


def test_typical_plays_come_from_at_least_4_new_songs():
    plays = {"a": new(10), "b": new(20), "c": new(30), "d": new(40), "e": new(5), "f": new(5), "g": new(5)}
    result = check(["a b c d", "e f g"], (), {**plays, "h": older(50)})
    assert scale(result) == {"One": 25}
    assert not result["plays_check_enabled"]
    # Neither a song heard before this year nor one not played this year helps.
    for h in (older(5), [2000]):
        assert scale(check(["a b c d", "e f g h"], (), {**plays, "h": h})) == {"One": 25}
    # One first played in the last 30 days does.
    result = check(["a b c d", "e f g h"], (), {**plays, "h": new(5, first=1)})
    assert scale(result) == {"One": 25, "Two": 5}
    assert result["plays_check_enabled"]


def test_only_plays_in_the_period_count():
    plays = {name: [100, 20, 20, 20] for name in "abcd"}
    assert scale(check(["a b c d"], (), plays, period="180d")) == {"One": 4}
    assert scale(check(["a b c d"], (), plays, period="90d")) == {}  # first heard before it


# New songs in One: more than three quarters of them is over 37.5 plays.
ONE = {"a": new(10), "b": new(20), "c": new(30), "d": new(40)}


# --- Plays: moving up ---------------------------------------------------------------


@pytest.mark.parametrize("plays, flagged", [(37, False), (38, True)])
def test_a_new_song_moves_up_by_out_playing_most_of_the_next_ranking(plays, flagged):
    result = check(["a b c d", "x"], (), {**ONE, "x": new(plays)})
    assert ("x" in flags(result, "plays")) == flagged


def test_what_moving_up_says():
    result = check(["a b c d", "x"], (), {**ONE, "x": new(38)})
    [flag] = found(result, "x")["flags"]
    assert flag == {
        "check": "plays",
        "text": "38 plays in the period - 1.5× a typical One song you first heard in the period (25)",
        "points": 1,
        "chart": {
            "type": "plays",
            "plays": 38,
            "caption": "Plays in the period",
            "typical": {"name": "One", "plays": 25},
        },
        "played_more": True,
        "tier": 0,
    }
    assert moves(result, "x") == ["Move to One"]


def test_a_new_song_can_move_up_several_rankings():
    two = {"e": new(4), "f": new(8), "g": new(12), "h": new(16)}  # over 15
    tiers = ["a b c d", "e f g h", "x"]
    assert flags(check(tiers, (), {**ONE, **two, "x": new(15)}), "plays") == {}
    assert flags(check(tiers, (), {**ONE, **two, "x": new(16)}), "plays")["x"]["tier"] == 1
    top = flags(check(tiers, (), {**ONE, **two, "x": new(38)}), "plays")["x"]
    assert (top["tier"], top["points"]) == (0, 2)
    # It can't skip over a ranking it doesn't out-play.
    one = {name: new(1) for name in "abcd"}
    assert "x" not in flags(check(tiers, (), {**one, **two, "x": new(15)}), "plays")


@pytest.mark.parametrize("plays, points", [(74, 1), (75, 2)])
def test_far_more_plays_are_worth_another_point(plays, points):
    result = check(["a b c d", "x"], (), {**ONE, "x": new(plays)})
    assert flags(result, "plays")["x"]["points"] == points


def test_moving_up_needs_at_least_3_plays():
    one = {name: new(1) for name in "abcd"}
    for x, flagged in [(new(2), False), (new(3), True), (older(2), False), (older(3), True)]:
        assert ("x" in flags(check(["a b c d", "x"], (), {**one, "x": x}), "plays")) == flagged


@pytest.mark.parametrize("first, flagged", [(29, False), (30, True)])
def test_songs_first_played_in_the_last_30_days_are_not_judged(first, flagged):
    result = check(["a b c d", "x"], (), {**ONE, "x": new(50, first=first)})
    assert ("x" in flags(result, "plays")) == flagged


def test_moving_up_only_counts_plays_since_it_joined_its_ranking():
    def joined(after: int) -> dict:
        x = song("x", added=60)
        return check(["a b c d", [x]], (), {**ONE, "x": [100] * 50 + [60] * after})

    assert flags(joined(37), "plays") == {}
    flag = flags(joined(38), "plays")["x"]
    assert flag["text"] == (
        "38 plays since you put it in Two (Oct 2024) - 1.5× a typical One song you first heard in the period (25)"
    )
    assert flag["chart"]["caption"] == "Plays since it joined Two"


@pytest.mark.parametrize("others, needs", [({"e": 2, "f": 4, "g": 6, "h": 8}, 8), ({}, 7), ({"e": 9, "f": 9, "g": 9}, 7)])
def test_an_older_song_needs_most_of_the_older_songs_and_three_quarters_of_a_new_one(others, needs):
    """New songs in One have 8 plays, and three quarters of that is 6. Over
    7.5 plays is more than most of the older ones, when there are 4."""
    plays = {**{name: new(8) for name in "abcd"}, **{name: older(n) for name, n in others.items()}}
    for n in (needs - 1, needs):
        result = check(["a b c d e f g h", "x"], (), {**plays, "x": older(n)})
        assert ("x" in flags(result, "plays")) == (n == needs)


def test_plays_from_before_the_period_do_not_help_an_older_song():
    plays = {**{name: new(8) for name in "abcd"}, "x": [2000] + [500] * 50 + [100] * 6}
    assert flags(check(["a b c d", "x"], (), plays), "plays") == {}


def test_an_older_song_moves_up_one_ranking_at_most():
    plays = {**{name: new(8) for name in "abcd"}, **{name: new(4) for name in "efgh"}}
    flag = flags(check(["a b c d", "e f g h", "x"], (), {**plays, "x": older(50)}), "plays")["x"]
    assert flag["tier"] == 1
    assert flag["text"] == (
        "50 plays in the period for a song you'd heard before it - "
        "12× a typical Two song you first heard in the period (4)"
    )
    # With no new songs to compare with in the ranking above, it stays.
    assert flags(check(["a b c d", "e", "x"], (), {**plays, "x": older(50)}), "plays") == {}


@pytest.mark.parametrize("plays, points", [(7, 1), (8, 2)])
def test_an_older_song_matching_a_typical_new_one_is_worth_another_point(plays, points):
    result = check(["a b c d", "x"], (), {**{name: new(8) for name in "abcd"}, "x": older(plays)})
    assert flags(result, "plays")["x"]["points"] == points


# --- Plays: moving down -------------------------------------------------------------


@pytest.mark.parametrize("plays, flagged", [(12, True), (13, False)])
def test_a_new_song_moves_down_when_most_of_the_ranking_below_out_plays_it(plays, flagged):
    result = check(["x", "a b c d"], (), {**ONE, "x": new(plays)})  # a quarter are under 12.5
    assert ("x" in flags(result, "plays")) == flagged
    if flagged:
        flag = flags(result, "plays")["x"]
        assert flag["text"] == "12 plays in the period - a typical Two song you first heard in the period has 25"
        assert (flag["tier"], flag["points"], flag["played_more"]) == (1, 1, False)
        assert moves(result, "x") == ["Move to Two"]


@pytest.mark.parametrize("plays, points", [(12, None), (11, 1), (7, 1), (6, 2)])
def test_moving_down_when_the_ranking_below_all_have_12_plays(plays, points):
    result = check(["x", "a b c d"], (), {**{name: new(12) for name in "abcd"}, "x": new(plays)})
    assert {key: f["points"] for key, f in flags(result, "plays").items()} == ({"x": points} if points else {})


def test_moving_down_several_rankings():
    plays = {**ONE, **{name: new(20) for name in "efgh"}, "x": new(6)}
    flag = flags(check(["x", "a b c d", "e f g h"], (), plays), "plays")["x"]
    assert (flag["tier"], flag["points"]) == (2, 3)


@pytest.mark.parametrize("plays, points", [(6, 2), (7, 1)])
def test_half_the_plays_or_fewer_are_worth_another_point(plays, points):
    result = check(["x", "a b c d"], (), {**ONE, "x": new(plays)})
    assert flags(result, "plays")["x"]["points"] == points


def test_songs_heard_before_the_period_or_not_played_in_it_never_move_down():
    for x in (older(1), [2000], []):
        assert flags(check(["x", "a b c d"], (), {**ONE, "x": x}), "plays") == {}


@pytest.mark.parametrize("period, enabled", [("7d", False), ("30d", False), ("90d", True), ("12m", True), ("all", True)])
def test_moving_down_needs_90_days(period, enabled):
    plays = {name: [*([35] if period not in ("7d", "30d") else []), *[1] * n] for name, n in [("a", 9), ("b", 9), ("c", 9), ("d", 9), ("x", 1)]}
    result = check(["x", "a b c d"], (), plays, period=period)
    assert result["demotions_enabled"] == enabled
    assert ("x" in flags(result, "plays")) == enabled


def test_a_30_day_period_judges_no_new_songs_moving_down_even_at_30_days_old():
    plays = {name: new(9, first=30) for name in "abcd"}
    result = check(["x", "a b c d"], (), {**plays, "x": new(1, first=30)}, period="30d")
    assert scale(result) == {"Two": 9}
    assert flags(result, "plays") == {}


# --- Yearly order vs plays this year ------------------------------------------------


def year_plays(count: int, up: int, **kwargs) -> dict:
    """Songs s0, s1... with fewer plays the lower they are in the yearly
    playlist, except that song number `up` has the most."""
    names = [f"s{n}" for n in range(count)]
    plays = {name: older(50 - n) for n, name in enumerate(names)}
    plays[names[up]] = older(99)
    return check([" ".join(names)], " ".join(names), plays, **kwargs)


@pytest.mark.parametrize("up, points", [(3, None), (4, 1), (5, 2), (6, 3)])
def test_a_song_more_than_a_quarter_away_from_its_plays_is_flagged(up, points):
    found_flags = flags(year_plays(12, up), "year_plays")
    assert {key: f["points"] for key, f in found_flags.items()} == ({f"s{up}": points} if points else {})


def test_what_the_yearly_plays_flag_says():
    result = year_plays(12, 6, period="7d")  # whatever the period
    flag = flags(result, "year_plays")["s6"]
    assert flag["text"] == "#7 in 2024, but #1 by plays this year - 6 places apart (99 plays)"
    assert flag["chart"] == {"type": "strip", "position": 7}
    assert flag["played_more"]
    assert moves(result, "s6") == []


def test_a_song_played_less_than_its_position_suggests():
    names = [f"s{n}" for n in range(8)]
    plays = {name: older(50 - n) for n, name in enumerate(names)} | {"s0": [2000]}
    result = check([" ".join(names)], " ".join(names), plays)
    assert {key: f["played_more"] for key, f in flags(result, "year_plays").items()} == {"s0": False}


def test_the_yearly_plays_check_needs_8_songs_to_judge():
    assert not year_plays(7, 6)["year_check_enabled"]
    assert flags(year_plays(7, 6), "year_plays") == {}
    assert year_plays(8, 6)["year_check_enabled"]
    assert set(flags(year_plays(8, 6), "year_plays")) == {"s6"}


def test_songs_never_played_or_only_just_are_left_out_of_the_yearly_plays_check():
    names = [f"s{n}" for n in range(8)]
    for last in ({}, {"s7": new(99, first=29)}):
        result = check([" ".join(names)], " ".join(names), {**{name: older(5) for name in names[:7]}, **last})
        assert not result["year_check_enabled"]


def test_songs_with_equal_plays_keep_their_yearly_order():
    names = [f"s{n}" for n in range(12)]
    assert check([" ".join(names)], " ".join(names), {name: older(5) for name in names})["results"] == []


# --- Songs in more than one ranking --------------------------------------------------


def test_songs_in_more_than_one_ranking():
    result = check(["a x", "b", [song("x", added=500)]])
    x = found(result, "x")
    assert [f["text"] for f in x["flags"]] == ["In more than one ranking playlist: One, Three"]
    assert moves(result, "x") == ["Keep only in One", "Keep only in Three"]
    assert x["tier_ids"] == ["one", "three"]
    assert x["tiers"] == [
        {"index": 0, "name": "One", "added": "2022-03-07"},
        {"index": 2, "name": "Three", "added": "2023-07-20"},
    ]
    assert len(result["results"]) == 1


def test_local_files_are_flagged_but_cannot_be_moved():
    local = song("x", is_local=True)
    assert found(check([[local], [local]]), "x")["moves"] == []


# --- What's reported ------------------------------------------------------------------


def test_only_songs_added_in_the_period():
    def run(only_added: bool, **added: float) -> dict:
        tier_two = [song(name, added=added.get(name, 1000)) for name in ("x", "y")]
        return check(["a b c d", tier_two], (), {**ONE, "x": new(50), "y": new(50)}, only_added=only_added)

    assert set(flags(run(False, x=150), "plays")) == {"x", "y"}
    limited = run(True, x=150)
    assert set(flags(limited, "plays")) == {"x"}
    assert limited["only_added_in_period"]
    assert scale(limited) == scale(run(False)) == {"One": 25}  # compared against the same songs


def test_a_song_added_to_any_of_its_rankings_in_the_period_is_kept():
    result = check([[song("x", added=1000)], [song("x", added=100)]], (), only_added=True)
    assert [r["key"] for r in result["results"]] == ["x"]


def test_only_added_songs_leaves_out_ones_in_no_ranking_even_for_all_time():
    def keys(only_added: bool) -> set[str]:
        return {r["key"] for r in check(["a b y", "c d y"], "a b x c d", period="all", only_added=only_added)["results"]}

    assert keys(False) == {"x", "y"}
    assert keys(True) == {"y"}


def test_dismissed_songs_stay_hidden_until_they_move():
    dismissed = {
        "x": {"tier_ids": ["one", "two"]},
        "y": {"tier_ids": ["one"]},
        "z": {"tier_ids": ["two"]},
    }
    result = check(["x y a", "x y z"], (), dismissed=dismissed)
    assert [r["key"] for r in result["results"]] == ["y"]
    assert (result["dismissed_hidden"], result["stale_dismissals"]) == (1, ["y"])  # z has nothing to hide
    # A song that's moved is reported even when nothing's wrong with it now.
    assert check(["z"], (), dismissed=dismissed)["stale_dismissals"] == ["z"]


def test_scores_add_up_to_5_at_most_with_the_strongest_first():
    names = [f"s{n}" for n in range(12)]
    year = names[:11]
    year.insert(0, "x")
    # x is in Three but first in the yearly playlist, and hardly played.
    plays = {**{name: older(50 - n) for n, name in enumerate(names)}, "x": older(0)}
    result = check([" ".join(names[:6]), " ".join(names[6:]) + " m", "x m"], " ".join(year), plays)
    x, m = result["results"]
    assert (x["key"], [f["points"] for f in x["flags"]], x["score"], x["strength_label"]) == ("x", [2, 3], 5, "Strong")
    assert (m["key"], m["score"], m["strength_label"]) == ("m", 1, "Mild")

    result = check([" ".join(names[:6]), " ".join(names[6:]), "x", "x"], " ".join(year), plays)
    assert [f["points"] for f in result["results"][0]["flags"]] == [1, 2, 3]
    assert result["results"][0]["score"] == 5


def test_equal_scores_are_ordered_by_how_many_flags():
    result = check(["a b c d e", "x", "x y"], "a y b x c d e", {"y": older(5)})
    assert [(r["key"], r["score"], len(r["flags"])) for r in result["results"]] == [("x", 2, 2), ("y", 2, 1)]


def test_equal_scores_are_ordered_by_plays():
    result = check(["p q r", "p q r"], (), {"q": older(5), "r": older(2)})
    assert [r["key"] for r in result["results"]] == ["q", "r", "p"]


@pytest.mark.parametrize("score, label", [(1, "Mild"), (2, "Mild"), (3, "Moderate"), (4, "Strong"), (5, "Strong")])
def test_strength_labels(score, label):
    assert ranking_check._strength_label(score) == label


def test_empty_playlists():
    result = check(["", ""], "")
    assert (result["results"], result["year_sections"], result["year_length"]) == ([], [], 0)


def test_the_scan_checks_what_it_fetches(monkeypatch):
    """find_inconsistencies itself: tops up the plays, then fetches."""
    calls = []
    playlists = {
        "1": {"name": "One", "tracks": songs("a b c d")},
        "2": {"name": "Two", "tracks": songs("x")},
        "y": {"name": "2024", "tracks": songs("a x b")},
    }
    plays = {**ONE, "x": new(38)}
    now = datetime.now(timezone.utc)

    def rows():
        calls.append("read plays")
        return [
            {"artist": "Artist", "name": name, "times": [int((now - timedelta(days=d)).timestamp()) for d in days]}
            for name, days in plays.items()
        ]

    def get_playlists(sp, ids, cancel_check):
        calls.append(ids)
        return {i: playlists[i] for i in ids}

    monkeypatch.setattr(ranking_check.scrobble_history, "sync", lambda cancel_check: calls.append("sync"))
    monkeypatch.setattr(ranking_check.scrobble_history, "track_scrobble_times", rows)
    monkeypatch.setattr(ranking_check.playlist_cache_module, "get_playlists", get_playlists)
    dismissed = {"x": {"tier_ids": ["moved"]}}
    result = ranking_check.find_inconsistencies("sp", [{"id": "1"}, {"id": "2"}], "y", "180d", False, dismissed)
    assert calls == ["sync", ["1", "2", "y"], "read plays"]
    assert [f["check"] for f in found(result, "x")["flags"]] == ["year_order", "plays"]
    assert result["tiers"] == [{"id": "1", "name": "One"}, {"id": "2", "name": "Two"}]
    assert (result["year_playlist_name"], result["period_label"]) == ("2024", "180 days")
    assert result["stale_dismissals"] == ["x"]


# --- The results page's view ----------------------------------------------------------


def result_with(key: str, *result_flags: tuple, plays: int = 0) -> dict:
    """A result with these (points, played_more, tier) flags, offering a
    move to each of the first three rankings."""
    return {
        "key": key,
        "flags": [{"points": p, "played_more": more, "tier": tier} for p, more, tier in result_flags],
        "moves": [{"tier": i, "label": f"Move to {name}"} for i, name in enumerate(NAMES[:3])],
        "reorder": ["advice"],
        "score": 5,
        "strength_label": "Strong",
        "plays": plays,
    }


@pytest.mark.parametrize("played_more", [True, False])
def test_the_view_is_the_100_strongest(played_more):
    results = [result_with(str(n), (1, True, 0)) for n in range(101)]
    shown = ranking_check.view(results, played_more)
    assert shown["total"] == 101
    assert [r["key"] for r in shown["results"]] == [str(n) for n in range(100)]


def test_the_played_more_view():
    results = [
        result_with("not more", (3, False, 2)),
        result_with("weak", (3, False, 2), (1, True, 0)),
        result_with("fewer flags", (3, True, None), plays=99),
        result_with("fewer plays", (1, True, 1), (2, True, None), plays=1),
        result_with("more plays", (1, True, 1), (2, True, None), plays=2),
        result_with("strong", (3, True, 1), (3, True, None)),
    ]
    before = copy.deepcopy(results)
    shown = ranking_check.view(results, True)
    assert results == before
    assert shown["total"] == 5
    assert [(r["key"], r["score"], r["strength_label"], [m["tier"] for m in r["moves"]]) for r in shown["results"]] == [
        ("strong", 5, "Strong", [1]),
        ("more plays", 3, "Moderate", [1]),
        ("fewer plays", 3, "Moderate", [1]),
        ("fewer flags", 3, "Moderate", []),
        ("weak", 1, "Mild", [0]),
    ]
    assert shown["results"][-1]["flags"] == [{"points": 1, "played_more": True, "tier": 0}]
    assert all(r["reorder"] == [] for r in shown["results"])
    assert ranking_check.view(results, False) == {"results": results, "total": 6}


# --- Periods --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "period, start",
    [
        ("7d", datetime(2024, 11, 24, 12, tzinfo=timezone.utc)),
        ("90d", datetime(2024, 9, 2, 12, tzinfo=timezone.utc)),
        ("12m", datetime(2023, 12, 1, 12, tzinfo=timezone.utc)),
        ("year", datetime(2024, 1, 1, tzinfo=timezone.utc)),
        ("unknown", datetime(2024, 1, 1, tzinfo=timezone.utc)),
    ],
)
def test_when_a_period_starts(period, start):
    assert ranking_check.period_start(period, NOW) == int(start.timestamp())


def test_all_time_starts_at_0():
    assert ranking_check.period_start("all", NOW) == 0


def test_this_year_starts_at_midnight_in_the_saved_time_zone():
    local_year.save_offset(13 * 60)
    new_year = datetime(2024, 12, 31, 11, tzinfo=timezone.utc)
    assert ranking_check.period_start("year", new_year) == int(new_year.timestamp())
    last_year = datetime(2023, 12, 31, 11, tzinfo=timezone.utc)
    assert ranking_check.period_start("year", new_year - timedelta(seconds=1)) == int(last_year.timestamp())


# --- Fitting the yearly order ---------------------------------------------------------


@pytest.mark.parametrize(
    "rankings, fitted",
    [
        ([], []),
        ([0, 0, 1, 1, 2], [0, 0, 1, 1, 2]),
        ([0, 2, 0, 0, 1], [0, 0, 0, 0, 1]),
        ([0, 1, 1, 0, 1], [0, 1, 1, 1, 1]),
        ([0, None, 0, 1, None, 1], [0, 0, 0, 1, 1, 1]),
        ([2, 2, 2], [2, 2, 2]),
        ([0, None, 1], [0, 1, 1]),  # either would fit, so it goes with the song below
    ],
)
def test_fit_year_order(rankings, fitted):
    assert ranking_check._fit_year_order(rankings, 3) == fitted


def test_the_fit_is_always_the_closest_there_is():
    def cost(rankings, fit):
        return sum(abs(r - f) for r, f in zip(rankings, fit) if r is not None)

    rng = random.Random(40)
    for _ in range(200):
        rankings = [rng.choice([0, 1, 2, None]) for _ in range(rng.randint(1, 7))]
        fitted = ranking_check._fit_year_order(rankings, 3)
        assert fitted == sorted(fitted)
        best = min(cost(rankings, fit) for fit in itertools.combinations_with_replacement(range(3), len(rankings)))
        assert cost(rankings, fitted) == best


# --- The same song on different releases ------------------------------------------------


def test_song_groups():
    tracks = [
        song("a", name="Gypsy"),
        song("b", name="Dreams", album="Album"),
        song("c", name="Sara"),
        song("d", name="Dreams - 2011 Remaster", album="Reissue"),
        song("e", name="Dreams - Live", album="Live"),
        song("f", name="Dreams", album="Long", duration_ms=400_000),
    ]
    assert ranking_check._song_groups(tracks) == {"a": 0, "b": 1, "c": 2, "d": 1, "e": 3, "f": 4}
    assert ranking_check._song_groups([]) == {}
