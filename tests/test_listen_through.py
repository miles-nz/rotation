from __future__ import annotations

import random
import time
from contextlib import closing

import pytest

import lastfm.scrobble_history as scrobble_history
import listen_through.run as listen_through
from conftest import make_track

STARTED = int(time.time()) - 1_000_000


def song(number: int, name: str | None = None, artists: str | None = None, unit: int | None = None) -> dict:
    """Song number n in the order: "Song n" by "Artist n", on its own."""
    track = make_track(name or f"Song {number}", uri=f"spotify:track:{number}", artists=artists or f"Artist {number}")
    return {**track, "unit": number if unit is None else unit}


def songs(count: int, start: int = 0) -> list[dict]:
    return [song(i) for i in range(start, start + count)]


def new_run(order: list[dict], **fields) -> dict:
    return {
        "started_at": STARTED,
        "playlist_id": "up-next",
        "playlist_name": "Up next",
        "songs": order,
        "put_back": [],
        "updated_at": None,
        "update_error": None,
        **fields,
    }


def scrobble(*plays: tuple[str, str], at: int = STARTED + 100) -> None:
    """Records plays as (artist, name), a minute apart, in the order given."""
    rows = [
        {
            "timestamp": at + i * 60,
            "artist": artist,
            "name": name,
            "artist_mbid": None,
            "mbid": None,
            "album": "",
            "album_mbid": None,
            "image_url": None,
        }
        for i, (artist, name) in enumerate(plays)
    ]
    with closing(scrobble_history._connect()) as conn, scrobble_history._transaction(conn):
        scrobble_history._insert_scrobbles(conn, rows)


def play(*numbers: int, at: int = STARTED + 100) -> None:
    scrobble(*((f"Artist {n}", f"Song {n}") for n in numbers), at=at)


def numbers(uris) -> list[int]:
    return [int(uri.split(":")[-1]) for uri in uris]


def heard(run: dict) -> list[int]:
    return sorted(numbers(listen_through.progress(run)["heard"]))


# --- Matching scrobbles to songs ------------------------------------------------


@pytest.mark.parametrize(
    "scrobbled, in_order",
    [
        (("Artist", "Song"), ("Artist", "Song")),
        (("ARTIST", "song"), ("Artist", "Song")),
        (("Andrés", "Cafe"), ("Andres", "Café")),
        (("L.A.B.", "Can’t Stop"), ("l.a.b", "Can't Stop")),
        (("Jay Z", "99 Problems"), ("JAY-Z", "99 Problems")),
        (("Simon and Garfunkel", "Me & You"), ("Simon & Garfunkel", "Me and You")),
        (("Artist", "Song - 2011 Remaster"), ("Artist", "Song")),
        (("Artist", "Song"), ("Artist", "Song (Remastered)")),
        (("Artist", "Song (Radio Edit)"), ("Artist", "Song")),
        (("Artist", "Song"), ("Artist", "Song - Radio Edit")),
        (("Hall & Oates", "Maneater"), ("Daryl Hall & John Oates", "Maneater")),
        (("Daryl Hall and John Oates", "Maneater"), ("Hall & Oates", "Maneater")),
        # Last.fm may name the first artist, or all of them.
        (("Artist", "Song"), ("Artist, Guest", "Song")),
        (("Artist, Guest", "Song"), ("Artist, Guest", "Song")),
        (("Artist", "?"), ("Artist", "?")),
    ],
)
def test_scrobbles_that_match(scrobbled, in_order):
    scrobble(scrobbled)
    artists, name = in_order
    assert heard(new_run([song(0, name, artists)])) == [0]


@pytest.mark.parametrize(
    "scrobbled, in_order",
    [
        (("Artist", "Soul & <3"), ("Artist", "<3 & Soul")),
        (("Artist", "Song (Live)"), ("Artist", "Song")),
        (("Artist", "Song"), ("Artist", "Song - Live")),
        (("Artist", "Song - Someone Remix"), ("Artist", "Song")),
        (("Someone Else", "Song"), ("Artist", "Song")),
        (("Nobody", "Song"), ("Artist, Guest", "Song")),
        # Sharing a word isn't enough, and "and" isn't a word of the name.
        (("John Smith", "Song"), ("John Jones", "Song")),
        (("And", "Song"), ("This and That", "Song")),
        (("Artist", "?"), ("Artist", "!")),
    ],
)
def test_scrobbles_that_do_not_match(scrobbled, in_order):
    scrobble(scrobbled)
    artists, name = in_order
    assert heard(new_run([song(0, name, artists)])) == []


def test_plays_before_the_start_do_not_count():
    play(0, at=STARTED - 1)
    play(1, at=STARTED)
    assert heard(new_run(songs(3))) == [1]


def test_heard_is_when_it_was_first_played():
    play(0, at=STARTED + 10)
    play(0, at=STARTED + 5000)
    assert listen_through.progress(new_run(songs(1)))["heard"] == {"spotify:track:0": STARTED + 10}


def twice_in_order() -> list[dict]:
    """The same song at 0 and 15, with others between."""
    order = songs(20)
    order[0], order[15] = song(0, "Same", "Artist"), song(15, "Same", "Artist")
    return order


def test_a_song_in_the_order_twice_takes_one_play_each():
    scrobble(("Artist", "Same"))
    assert heard(new_run(twice_in_order())) == [0]
    scrobble(("Artist", "Same"), at=STARTED + 9000)
    assert heard(new_run(twice_in_order())) == [0, 15]


def test_a_play_counts_for_the_copy_still_coming_up():
    play(1, 2, 3, 4, 5)  # goes past the first copy
    scrobble(("Artist", "Same"), at=STARTED + 9000)
    assert heard(new_run(twice_in_order())) == [1, 2, 3, 4, 5, 15]


# --- Skips ----------------------------------------------------------------------


def skipped(run: dict) -> list[int]:
    return listen_through.progress(run)["skipped"]


def test_a_song_is_skipped_once_five_of_the_next_ten_are_heard():
    run = new_run(songs(30))
    play(1, 2, 3, 4)
    assert skipped(run) == []
    play(5, at=STARTED + 9000)
    assert skipped(run) == [0]


def test_only_the_next_ten_songs_count_towards_a_skip():
    play(7, 8, 9, 10, 11)
    # Four of 0's next ten. Songs 1 to 6 have all five in theirs.
    assert skipped(new_run(songs(30))) == [1, 2, 3, 4, 5, 6]


def test_a_skipped_song_is_not_up_next():
    play(1, 2, 3, 4, 5)
    state = listen_through.progress(new_run(songs(10)))
    assert state["up_next"] == [6, 7, 8, 9]
    assert state["counts"] == {"total": 10, "heard": 5, "skipped": 1, "unavailable": 0, "left": 4}


def test_a_song_put_back_returns_to_up_next_and_is_not_skipped_again():
    listen_through._save(new_run(songs(20)))
    play(1, 2, 3, 4, 5)
    assert skipped(listen_through.load()) == [0]

    listen_through.put_back(["spotify:track:0"])
    play(6, 7, 8, at=STARTED + 9000)
    state = listen_through.progress(listen_through.load())
    assert state["skipped"] == []
    assert state["up_next"][:2] == [0, 9]


def test_songs_that_cannot_be_played_are_not_skipped():
    play(1, 2, 3, 4, 5)
    state = listen_through.progress(new_run(songs(10), unavailable=["spotify:track:0", "spotify:track:8"]))
    assert (state["skipped"], state["unavailable"]) == ([], [0, 8])
    assert state["up_next"] == [6, 7, 9]
    assert state["counts"] == {"total": 10, "heard": 5, "skipped": 0, "unavailable": 2, "left": 3}


def test_songs_marked_as_played_count_as_heard():
    listen_through._save(new_run(songs(10)))
    assert listen_through.mark_played(["spotify:track:0", "spotify:track:1"]) == 2
    assert listen_through.mark_played(["spotify:track:1"]) == 0
    assert heard(listen_through.load()) == [0, 1]

    # They count towards skipping the ones before them too.
    listen_through.mark_played([f"spotify:track:{i}" for i in (3, 4, 5)])
    play(6, 7)
    assert skipped(listen_through.load()) == [2]


# --- Up next --------------------------------------------------------------------


def test_up_next_holds_500_songs():
    assert listen_through.progress(new_run(songs(700)))["up_next"] == list(range(500))
    play(0, 1)
    assert listen_through.progress(new_run(songs(700)))["up_next"] == list(range(2, 502))


def test_up_next_does_not_split_a_joined_run():
    order = songs(700)
    for i in range(498, 502):
        order[i]["unit"] = 498
    assert listen_through.progress(new_run(order))["up_next"] == list(range(498))
    play(0, 1)  # now there's room for all four
    assert listen_through.progress(new_run(order))["up_next"] == list(range(2, 502))


# --- The order --------------------------------------------------------------------


def assert_together(order: list[dict], chain: list[int]) -> None:
    uris = numbers(t["uri"] for t in order)
    at = uris.index(chain[0])
    assert uris[at : at + len(chain)] == chain
    units = {t["unit"] for t in order[at : at + len(chain)]}
    assert len(units) == 1
    assert [t["unit"] for t in order].count(units.pop()) == len(chain)


@pytest.mark.parametrize("seed", range(5))
def test_shuffle(seed):
    chosen = songs(60)
    chains = [[song(3), song(4), song(5)], [song(40), song(20)], [song(8), song(999)]]
    order = listen_through.shuffle(chosen, chains, random.Random(seed))
    assert sorted(numbers(t["uri"] for t in order)) == list(range(60))
    assert numbers(t["uri"] for t in order) != list(range(60))
    assert_together(order, [3, 4, 5])
    assert_together(order, [40, 20])
    assert_together(order, [8])  # its other half isn't in the list


def test_rebuild_keeps_heard_and_skipped_songs():
    listen_through._save(new_run(songs(20)))
    play(1, 2, 3, 4, 5)  # and so 0 is skipped

    # 18 and 19 go, 20 to 24 are new, and heard songs needn't be in the list.
    result = listen_through.rebuild(songs(23, start=2)[:16] + songs(5, start=20), [], random.Random(1))
    assert result == {"heard": 5, "skipped": 1, "to_come": 17, "new": 5, "gone": 2}

    run = listen_through.load()
    order = numbers(t["uri"] for t in run["songs"])
    assert order[:6] == [0, 1, 2, 3, 4, 5]
    assert sorted(order[6:]) == list(range(6, 18)) + list(range(20, 25))
    assert order[6:] != sorted(order[6:])
    assert (heard(run), skipped(run)) == ([1, 2, 3, 4, 5], [0])
    assert run["kept_skipped"] == ["spotify:track:0"]
    assert listen_through.progress(run)["up_next"] == list(range(6, 23))


def test_rebuild_joins_songs_and_starts_with_ones_put_back():
    listen_through._save(new_run(songs(20)))
    play(1, 2, 3, 4, 5)
    listen_through.put_back(["spotify:track:0"])
    listen_through.rebuild(songs(20), [[song(10), song(15), song(7)]], random.Random(1))

    order = listen_through.load()["songs"]
    assert numbers(t["uri"] for t in order)[:6] == [1, 2, 3, 4, 5, 0]
    assert_together(order, [10, 15, 7])


def test_rebuild_leaves_out_another_release_of_a_song_already_heard():
    listen_through._save(new_run(songs(3)))
    play(0)
    listen_through.rebuild([song(1), song(50, "Song 0 - 2011 Remaster", "Artist 0")], [], random.Random(1))
    assert numbers(t["uri"] for t in listen_through.load()["songs"]) == [0, 1]


@pytest.mark.parametrize("seed", range(20))
def test_add_song_goes_among_those_still_to_come(seed):
    order = songs(12)
    for i in (7, 8, 9):
        order[i]["unit"] = 7
    listen_through._save(new_run(order))
    play(0, 1, 2, 3, 4)

    result = listen_through.add_song(song(99), random.Random(seed))
    after = listen_through.load()["songs"]
    place = numbers(t["uri"] for t in after).index(99)
    assert place >= 5
    assert result == {"ahead": place - 5}
    assert_together(after, [7, 8, 9])
    assert_together(after, [99])


def test_add_song_keeps_away_from_its_own_artist():
    order = songs(12)
    order[4] = song(4, artists="Artist 99, Guest")
    for seed in range(20):
        listen_through._save(new_run(order))
        listen_through.add_song(song(99), random.Random(seed))
        after = numbers(t["uri"] for t in listen_through.load()["songs"])
        assert abs(after.index(99) - after.index(4)) > 1


def test_add_song_refuses_one_already_in_the_order():
    listen_through._save(new_run(songs(5)))
    play(0)
    with pytest.raises(listen_through.AlreadyIn) as error:
        listen_through.add_song(song(0))
    assert error.value.heard
    with pytest.raises(listen_through.AlreadyIn) as error:
        listen_through.add_song(song(50, "Song 3 (Remastered)", "Artist 3"))
    assert (error.value.song["uri"], error.value.heard) == ("spotify:track:3", False)
    assert len(listen_through.load()["songs"]) == 5


# --- Writing the up next playlist ---------------------------------------------------


class FakePlaylist:
    """Stands in for Spotify with one playlist, kept in memory. Anything but
    these calls, another playlist, or a call Spotify would refuse, fails."""

    def __init__(self, uris):
        self.uris = list(uris)
        self.calls: list[str] = []

    def _call(self, name: str, playlist_id: str, uris=()) -> None:
        assert playlist_id == "up-next"
        assert len(uris) <= 100
        if name != "read":
            self.calls.append(name)

    def playlist_items(self, playlist_id, fields=None, limit=100, offset=0):
        self._call("read", playlist_id)
        page = self.uris[offset : offset + limit]
        more = offset + limit if offset + limit < len(self.uris) else None
        return {"items": [{"item": {"uri": uri}} for uri in page], "next": more}

    def next(self, results):
        return self.playlist_items("up-next", offset=results["next"])

    def playlist_remove_all_occurrences_of_items(self, playlist_id, uris):
        self._call("remove", playlist_id, uris)
        self.uris = [uri for uri in self.uris if uri not in uris]

    def playlist_add_items(self, playlist_id, uris, position=None):
        self._call("add", playlist_id, uris)
        position = len(self.uris) if position is None else position
        assert position <= len(self.uris)
        self.uris[position:position] = uris

    def playlist_replace_items(self, playlist_id, uris):
        self._call("replace", playlist_id, uris)
        self.uris = list(uris)


def write(current, wanted) -> FakePlaylist:
    playlist = FakePlaylist(current)
    listen_through.write_up_next(playlist, "up-next", list(wanted))
    assert playlist.uris == list(wanted)
    return playlist


def test_write_makes_no_changes_when_it_is_already_right():
    assert write("abc", "abc").calls == []
    assert write("", "").calls == []


def test_write_changes_the_playlist_in_place():
    assert write("abcd", "cdef").calls == ["remove", "add"]
    assert write("bcd", "abcd").calls == ["add"]  # one put back at the front
    assert write("abcd", "axbcyd").calls == ["add", "add"]
    assert write("abcd", "bd").calls == ["remove"]


def test_write_replaces_the_playlist_when_it_has_to():
    assert write("abcd", "dcba").calls == ["replace"]
    assert write("abca", "abc").calls == ["replace"]  # someone added a copy
    # Too many places to insert at one by one.
    kept = [f"kept{i}" for i in range(21)]
    assert write(kept, [u for k in kept for u in ("new " + k, k)]).calls == ["replace"]


def test_write_sends_at_most_100_songs_a_call():
    old, new = [f"old{i}" for i in range(250)], [f"new{i}" for i in range(250)]
    assert write(["kept"] + old, ["kept"] + new).calls == ["remove"] * 3 + ["add"] * 3
    assert write(list(reversed(new)), new).calls == ["replace", "add", "add"]


def test_write_always_leaves_exactly_the_wanted_songs():
    rng = random.Random(65)
    replaced = 0
    for _ in range(500):
        current = [f"s{i}" for i in range(rng.randrange(300))]
        wanted = [uri for uri in current if rng.random() < 0.97] + [f"n{i}" for i in range(rng.randrange(250))]
        for _ in range(rng.randrange(4)):
            wanted.insert(rng.randrange(len(wanted) + 1), f"back{rng.random()}")
        if rng.random() < 0.2:
            rng.shuffle(wanted)
        if current and rng.random() < 0.1:
            current.append(rng.choice(current))
        replaced += "replace" in write(current, wanted).calls
    assert 50 < replaced < 250
