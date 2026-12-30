from __future__ import annotations

import random

import pytest
from conftest import make_track

import playlists.removal_history as removal_history


class FakeSpotify:
    """Playlists kept in memory. Adding songs is the only call there is, and
    it fails if Spotify would refuse it."""

    def __init__(self, playlists: dict[str, list[str]]) -> None:
        self.playlists = playlists
        self.adds = 0
        self.fail_on_add: int | None = None

    def playlist_add_items(self, playlist_id, uris, position=None):
        self.adds += 1
        if self.adds == self.fail_on_add:
            raise ConnectionError()
        current = self.playlists[playlist_id]
        position = len(current) if position is None else position
        assert 1 <= len(uris) <= 100
        assert 0 <= position <= len(current)
        assert not any(is_local(uri) for uri in uris)
        current[position:position] = uris


def is_local(uri: str) -> bool:
    return uri.startswith("local")


@pytest.fixture(autouse=True)
def read_from_the_fake(monkeypatch):
    def get_playlist(sp, playlist_id, *args, **kwargs):
        return {"name": playlist_id, "tracks": [{"uri": uri} for uri in sp.playlists[playlist_id]]}

    monkeypatch.setattr(removal_history.playlist_cache_module, "get_playlist", get_playlist)


def remove(removed: str, **playlists: str) -> tuple[FakeSpotify, str]:
    """Removes songs from playlists the way the app does. Songs are given as
    "a b c". Returns Spotify afterwards and the history entry's id."""
    return remove_uris(removed.split(), {name: songs.split() for name, songs in playlists.items()})


def remove_uris(removed: list[str], playlists: dict[str, list[str]]) -> tuple[FakeSpotify, str]:
    entry_id = removal_history.record(
        "Playlist Cleanup",
        [
            removal_history.snapshot_removed(
                name, name.title(), [make_track(uri, uri=uri, is_local=is_local(uri)) for uri in uris], removed
            )
            for name, uris in playlists.items()
        ],
    )
    left = {name: [uri for uri in uris if uri not in removed] for name, uris in playlists.items()}
    return FakeSpotify(left), entry_id


def restore(sp: FakeSpotify, entry_id: str, *keys: str) -> list[dict]:
    """Restores the songs with these keys, or everything."""
    return removal_history.restore(sp, entry_id, set(keys) or None)["playlists"]


def statuses(entry_id: str) -> str:
    [entry] = [e for e in removal_history.load_history() if e["id"] == entry_id]
    return " ".join(t["status"] for p in entry["playlists"] for t in p["removed"])


def summary(restored: int, already_back: int = 0, in_place: bool = True, name: str = "Mix") -> dict:
    return {"playlist_name": name, "restored": restored, "already_back": already_back, "in_place": in_place}


# --- An unchanged playlist: songs go back where they were ---------------------------


def test_everything_goes_back_where_it_was():
    sp, entry_id = remove("a c d", mix="a b c d a e")
    assert restore(sp, entry_id) == [summary(4)]
    assert sp.playlists["mix"] == "a b c d a e".split()
    assert sp.adds == 2  # c, d and the second a were next to each other
    assert statuses(entry_id) == "restored restored restored restored"


def test_songs_can_go_back_a_few_at_a_time():
    sp, entry_id = remove("a c e", mix="a b c d e")
    assert restore(sp, entry_id, "mix::4") == [summary(1)]
    assert sp.playlists["mix"] == "b d e".split()
    assert statuses(entry_id) == "removed removed restored"
    assert restore(sp, entry_id, "mix::2") == [summary(1)]
    assert sp.playlists["mix"] == "b c d e".split()
    assert restore(sp, entry_id) == [summary(1)]
    assert sp.playlists["mix"] == "a b c d e".split()


def test_restoring_twice_adds_nothing_the_second_time():
    sp, entry_id = remove("a", mix="a b")
    restore(sp, entry_id)
    assert restore(sp, entry_id) == []
    assert restore(sp, entry_id, "mix::0") == []
    assert sp.playlists["mix"] == ["a", "b"]


def test_local_files_stay_out_and_the_rest_still_line_up():
    sp, entry_id = remove("local1 b local2 d", mix="local1 a b local2 c d")
    assert restore(sp, entry_id) == [summary(2)]
    assert sp.playlists["mix"] == "a b c d".split()
    assert statuses(entry_id) == "removed restored removed restored"
    assert restore(sp, entry_id, "mix::0") == []


def test_only_the_chosen_playlist_is_restored():
    sp, entry_id = remove("a", mix="a b", other="a c")
    assert restore(sp, entry_id, "other::0") == [summary(1, name="Other")]
    assert sp.playlists == {"mix": ["b"], "other": ["a", "c"]}
    assert restore(sp, entry_id) == [summary(1)]
    assert sp.playlists == {"mix": ["a", "b"], "other": ["a", "c"]}


def test_long_runs_are_added_100_at_a_time():
    uris = [f"song {n}" for n in range(300)]
    sp, entry_id = remove_uris(uris[10:260], {"mix": list(uris)})
    assert restore(sp, entry_id) == [summary(250)]
    assert sp.playlists["mix"] == uris
    assert sp.adds == 3


def test_random_removals_go_back_in_place_in_any_order():
    rng = random.Random(36)
    for _ in range(100):
        songs = [rng.choice("abcdefgh") for _ in range(rng.randint(1, 12))] + ["local"] * rng.randint(0, 2)
        rng.shuffle(songs)
        removed = rng.sample(sorted(set(songs)), rng.randint(1, len(set(songs))))
        sp, entry_id = remove_uris(removed, {"mix": songs})
        out = {i for i, uri in enumerate(songs) if uri in removed}
        while True:
            assert sp.playlists["mix"] == [uri for i, uri in enumerate(songs) if i not in out]
            waiting = sorted(i for i in out if not is_local(songs[i]))
            if not waiting:
                break
            chosen = rng.sample(waiting, rng.randint(1, len(waiting)))
            assert restore(sp, entry_id, *(f"mix::{i}" for i in chosen)) == [summary(len(chosen))]
            out -= set(chosen)


# --- A playlist that's changed since: songs go on the end ----------------------------


@pytest.mark.parametrize(
    "now",
    [
        "b d new",  # added to
        "d b",  # reordered
        "b",  # something else removed
        "",
    ],
)
def test_a_changed_playlist_gets_its_songs_on_the_end(now):
    sp, entry_id = remove("c a", mix="a b c d")
    sp.playlists["mix"] = now.split()
    assert restore(sp, entry_id) == [summary(2, in_place=False)]
    assert sp.playlists["mix"] == now.split() + ["a", "c"]


def test_many_songs_go_on_the_end_100_at_a_time():
    uris = [f"song {n}" for n in range(250)]
    sp, entry_id = remove_uris(uris, {"mix": list(uris)})
    sp.playlists["mix"] = ["new"]
    assert restore(sp, entry_id) == [summary(250, in_place=False)]
    assert sp.playlists["mix"] == ["new"] + uris


def test_a_song_already_put_back_by_hand_is_not_added_again():
    sp, entry_id = remove("a c", mix="a b c")
    sp.playlists["mix"] = ["b", "a"]
    assert restore(sp, entry_id) == [summary(1, already_back=1, in_place=False)]
    assert sp.playlists["mix"] == ["b", "a", "c"]
    assert statuses(entry_id) == "already_back restored"


def test_only_the_missing_copy_of_a_song_is_added():
    sp, entry_id = remove("a", mix="a b a")
    sp.playlists["mix"] = ["b", "a"]
    assert restore(sp, entry_id) == [summary(1, already_back=1, in_place=False)]
    assert sp.playlists["mix"] == ["b", "a", "a"]


# --- When something goes wrong ------------------------------------------------------


def test_songs_restored_before_a_failure_are_not_added_again():
    sp, entry_id = remove("a", mix="a b", other="a b")
    sp.fail_on_add = 2
    with pytest.raises(ConnectionError):
        restore(sp, entry_id)
    assert statuses(entry_id) == "restored removed"
    assert restore(sp, entry_id) == [summary(1, name="Other")]
    assert sp.playlists == {"mix": ["a", "b"], "other": ["a", "b"]}


def test_a_failure_partway_through_a_playlist_leaves_no_extra_copies():
    sp, entry_id = remove("a c", mix="a b c")
    sp.fail_on_add = 2
    with pytest.raises(ConnectionError):
        restore(sp, entry_id)
    assert sp.playlists["mix"] == ["a", "b"]
    assert restore(sp, entry_id) == [summary(1, already_back=1, in_place=False)]
    assert sp.playlists["mix"] == ["a", "b", "c"]


def test_other_entries_are_left_alone():
    _, older = remove("a", mix="a b")
    sp, newer = remove("b", mix="b c")
    restore(sp, newer)
    assert (statuses(older), statuses(newer)) == ("removed", "restored")


def test_an_entry_that_is_no_longer_in_the_history():
    assert removal_history.restore(FakeSpotify({}), "gone") is None
