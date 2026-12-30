from __future__ import annotations

from contextlib import closing

import pytest

import lastfm.scrobble_history as history


def scrobble(timestamp: int, name: str = "Song", artist: str = "Artist", album: str = "Album", **fields) -> dict:
    return {
        "timestamp": timestamp,
        "artist": artist,
        "name": name,
        "album": album,
        "artist_mbid": None,
        "mbid": None,
        "album_mbid": None,
        "image_url": None,
        **fields,
    }


def store(*scrobbles: dict) -> None:
    with closing(history._connect()) as conn, history._transaction(conn):
        history._insert_scrobbles(conn, list(scrobbles))


def test_scrobbles_between():
    store(scrobble(30), scrobble(10, "First", image_url="cover.jpg"), scrobble(20, "No album", album=""), scrobble(9))
    assert history.scrobbles_between(10, 30) == [
        {"timestamp": 10, "artist": "Artist", "name": "First", "album": "Album", "image_url": "cover.jpg"},
        {"timestamp": 20, "artist": "Artist", "name": "No album", "album": "", "image_url": None},
    ]


def test_the_same_scrobble_is_only_stored_once():
    store(scrobble(10), scrobble(10))
    store(scrobble(10), scrobble(10, "Another at the same time"))
    assert history.track_plays() == [("Artist", "Song", 1), ("Artist", "Another at the same time", 1)]


def test_load_and_lookup():
    store(scrobble(20), scrobble(10, "SONG", "ARTIST"), scrobble(30))
    data = history.load()
    assert history.lookup(data, " artist ", " Song ") == {"first": 10, "last": 30}
    assert history.lookup(data, "Artist", "Never played") == {}


def test_album_plays():
    store(
        scrobble(1),
        scrobble(2, "Another song"),
        scrobble(3, album=""),
        scrobble(4, artist="Someone Else", image_url="cover.jpg"),
    )
    assert sorted(history.album_plays(), key=lambda a: a["artist"]) == [
        {"artist": "Artist", "album": "Album", "image_url": None, "plays": 2},
        {"artist": "Someone Else", "album": "Album", "image_url": "cover.jpg", "plays": 1},
    ]


def test_track_plays():
    store(scrobble(10), scrobble(20), scrobble(30), scrobble(20, "Other"))
    assert sorted(history.track_plays()) == [("Artist", "Other", 1), ("Artist", "Song", 3)]
    # All time, then since each time given, in the order given.
    assert sorted(history.track_plays_since([30, 20, 31])) == [("Artist", "Other", 1, 0, 1, 0), ("Artist", "Song", 3, 1, 2, 0)]
    assert sorted(history.first_plays()) == [("Artist", "Other", 20), ("Artist", "Song", 10)]


def test_missing_ids_and_images_are_filled_in_but_never_overwritten():
    def saved() -> tuple:
        with closing(history._connect()) as conn:
            return conn.execute(
                "SELECT ar.mbid, t.mbid, al.mbid, al.image_url "
                "FROM artists ar JOIN tracks t ON t.artist_id = ar.id JOIN albums al ON al.artist_id = ar.id"
            ).fetchone()

    def ids(n: int) -> dict:
        return {"artist_mbid": f"artist {n}", "mbid": f"track {n}", "album_mbid": f"album {n}", "image_url": f"{n}.jpg"}

    store(scrobble(1))
    assert saved() == (None, None, None, None)
    store(scrobble(2, **ids(1)))
    assert saved() == ("artist 1", "track 1", "album 1", "1.jpg")
    store(scrobble(3, **ids(2)), scrobble(4))
    assert saved() == ("artist 1", "track 1", "album 1", "1.jpg")


def test_a_failed_write_stores_nothing():
    with pytest.raises(KeyError):
        store(scrobble(1), {"timestamp": 2})
    assert history.track_plays() == []


def test_reads_are_empty_before_anything_is_stored(data_dir):
    assert history.load() == {}
    assert history.scrobbles_between(0, 100) == []
    assert history.album_plays() == []
    assert history.track_plays() == []
    assert history.track_plays_since([0]) == []
    assert history.first_plays() == []
    assert list(data_dir.iterdir()) == []  # and don't create the database
