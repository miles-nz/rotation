from __future__ import annotations

from conftest import make_track

import playlists.playlist_cleanup as playlist_cleanup


def removals(tracks: list[dict], field: str, operator: str, value: str, value2: str | None = None) -> list[dict]:
    return playlist_cleanup.find_removals_from_tracks("Playlist", tracks, field, operator, value, value2)


def test_songs_that_do_not_match_are_removed():
    tracks = [make_track(str(year), release_year=year) for year in (1999, 2000, 2005, 2010, 2011)]
    assert [t["name"] for t in removals(tracks, "release_year", "between", "2000", "2010")] == ["1999", "2011"]
    assert [t["name"] for t in removals(tracks, "release_year", "after", "2005")] == ["1999", "2000", "2005"]
    assert removals(tracks, "release_year", "after", "1990") == []


def test_removals_are_sorted_by_artist_then_name_ignoring_case():
    tracks = [
        make_track(name, artists=artist, release_year=2000)
        for artist, name in [("beta", "b"), ("Alpha", "Z"), ("Beta", "A"), ("alpha", "y"), ("Gamma", "a")]
    ]
    found = removals(tracks, "release_year", "after", "2010")
    assert [(t["artists"], t["name"]) for t in found] == [
        ("alpha", "y"),
        ("Alpha", "Z"),
        ("Beta", "A"),
        ("beta", "b"),
        ("Gamma", "a"),
    ]


def test_what_a_removal_contains():
    details = {
        "uri": "spotify:track:Song",
        "name": "Song",
        "artists": "Artist",
        "added_at": "2024-01-01T00:00:00Z",
        "duration_ms": 200_000,
    }
    assert removals([make_track()], "release_year", "after", "2020") == [{**details, "genres": None}]
    assert removals([make_track(genres=["pop"])], "genre", "contains", "rock") == [{**details, "genres": ["pop"]}]
