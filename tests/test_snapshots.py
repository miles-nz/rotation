from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

import playlists.snapshots as snapshots
from conftest import make_track

DAY_0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def day(number: int) -> datetime:
    return DAY_0 + timedelta(days=number)


def tracks(names: str) -> list[dict]:
    """A track per word. One starting with "local" is a local file."""
    return [make_track(name, is_local=name.startswith("local")) for name in names.split()]


def names(items: list[dict]) -> list[str]:
    return [t["name"] for t in items]


def uris(names_: str) -> list[str]:
    return [t["uri"] for t in tracks(names_)]


def plan(target: str, current: str) -> dict:
    return snapshots.plan_rollback("playlist", tracks(target), tracks(current))


def apply(plan_: dict, current: list[dict]) -> list[str]:
    """What the playlist holds after the plan, going by what Spotify does:
    removing a uri takes out every copy, and each insert goes in at its
    position in the playlist as it is by then."""
    if plan_["method"] == "replace":
        return list(plan_["replace_uris"])
    result = [t["uri"] for t in current if t["uri"] not in plan_["delete_uris"]]
    for step in plan_["insert_steps"]:
        assert step["position"] <= len(result), "Spotify rejects a position past the end"
        assert len(step["uris"]) <= 100, "Spotify takes 100 tracks a call"
        result[step["position"] : step["position"]] = step["uris"]
    return result


# --- diff ---------------------------------------------------------------------


def test_diff_counts_copies():
    added, removed = snapshots.diff(tracks("a b a"), tracks("a b"))
    assert added == []
    assert names(removed) == ["a"]


def test_diff_gives_removed_tracks_their_snapshot_position():
    _, removed = snapshots.diff(tracks("a b c d"), tracks("c a"))
    assert [(t["name"], t["index"]) for t in removed] == [("b", 1), ("d", 3)]


def test_diff_lists_added_tracks_in_their_current_order():
    added, removed = snapshots.diff(tracks("a b"), tracks("z a y b x"))
    assert names(added) == ["z", "y", "x"]
    assert removed == []


def test_diff_ignores_a_change_of_order():
    assert snapshots.diff(tracks("a b c"), tracks("c a b")) == ([], [])


# --- plan_rollback ------------------------------------------------------------


def test_rollback_of_an_unchanged_playlist():
    result = plan("a b c", "a b c")
    assert result["unchanged"]
    assert (result["to_add"], result["to_remove"], result["moved"]) == ([], [], 0)
    assert (result["delete_uris"], result["insert_steps"]) == ([], [])


def test_rollback_puts_a_removed_track_back_in_its_place():
    result = plan("a b c", "a c")
    assert not result["unchanged"]
    assert names(result["to_add"]) == ["b"]
    assert result["moved"] == 0
    assert result["delete_uris"] == []
    assert result["insert_steps"] == [{"position": 1, "uris": uris("b")}]


def test_rollback_deletes_an_added_track():
    result = plan("a b", "a x b")
    assert names(result["to_remove"]) == ["x"]
    assert result["delete_uris"] == uris("x")
    assert result["insert_steps"] == []


def test_rollback_reinserts_a_moved_track():
    result = plan("a b c d", "b c d a")
    assert (result["to_add"], result["to_remove"]) == ([], [])
    assert result["moved"] == 1
    assert result["delete_uris"] == uris("a")
    assert result["insert_steps"] == [{"position": 0, "uris": uris("a")}]


def test_rollback_reinserts_every_copy_of_a_deleted_uri():
    # Only the last "a" is out of place, but deleting it takes the first too.
    current = "a b c a d"
    result = plan("a b c d", current)
    assert result["delete_uris"] == uris("a")
    assert result["insert_steps"] == [{"position": 0, "uris": uris("a")}]
    assert apply(result, tracks(current)) == uris("a b c d")


def test_rollback_skips_missing_local_files():
    current = "b"
    result = plan("a local1 b local2 c", current)
    assert names(result["unrestorable"]) == ["local1", "local2"]
    assert names(result["to_add"]) == ["a", "c"]
    assert result["blocked"] == []
    assert result["insert_steps"] == [
        {"position": 0, "uris": uris("a")},
        {"position": 2, "uris": uris("c")},
    ]
    assert apply(result, tracks(current)) == result["expected_uris"] == uris("a b c")


def test_rollback_is_blocked_by_a_local_file_it_would_have_to_move():
    result = plan("local1 a b c", "a b c local1")
    assert result["method"] == "minimal"
    assert names(result["blocked"]) == ["local1"]


def test_rollback_is_not_blocked_by_local_files_that_stay_or_should_go():
    assert plan("local1 a b", "local1 b local2")["blocked"] == []


def every_other_missing(count: int) -> tuple[str, str]:
    """A snapshot, and the playlist with count separate tracks gone from it."""
    return (
        " ".join(f"keep{i} gone{i}" for i in range(count)),
        " ".join(f"keep{i}" for i in range(count)),
    )


def test_rollback_replaces_the_playlist_past_50_calls():
    assert plan(*every_other_missing(50))["method"] == "minimal"

    target, current = every_other_missing(51)
    result = plan(target, current)
    assert result["method"] == "replace"
    assert result["replace_uris"] == result["expected_uris"] == uris(target)
    assert result["moved"] == 51  # the tracks that stay lose their date added


def test_replacing_is_blocked_by_any_local_file_that_should_stay():
    target, current = every_other_missing(51)
    result = plan(f"local1 {target}", f"local1 {current} local2")
    assert result["method"] == "replace"
    assert names(result["blocked"]) == ["local1"]


def test_rollback_splits_a_long_run_into_calls_of_100():
    target = " ".join(f"t{i}" for i in range(250))
    result = plan(target, "")
    assert [(s["position"], len(s["uris"])) for s in result["insert_steps"]] == [(0, 100), (100, 100), (200, 50)]
    assert apply(result, []) == uris(target)


def test_rollback_of_liked_songs():
    result = snapshots.plan_rollback(snapshots.LIKED_SONGS_ID, tracks("a b"), tracks("x b"))
    assert result["method"] == "liked"
    assert (names(result["to_add"]), names(result["to_remove"])) == (["a"], ["x"])


@pytest.mark.parametrize("max_calls", [50, 3])
def test_rollback_plans_always_give_the_expected_playlist(monkeypatch, max_calls):
    """Random playlists with copies and local files. With few calls allowed,
    many of the plans are replacements."""
    monkeypatch.setattr(snapshots, "MAX_MINIMAL_ROLLBACK_CALLS", max_calls)
    rng = random.Random(39)
    pool = [f"t{i}" for i in range(12)] + ["local1", "local2"]
    methods = []
    for _ in range(1000):
        target = " ".join(rng.choices(pool, k=rng.randrange(15)))
        current = " ".join(rng.choices(pool, k=rng.randrange(15)))
        result = plan(target, current)
        if result["blocked"]:
            continue
        methods.append(result["method"])
        got = apply(result, tracks(current))
        assert got == result["expected_uris"], f"{current!r} -> {target!r}"
        # Everything from the snapshot is back, bar local files that had gone.
        lost = uris(" ".join(names(result["unrestorable"])))
        assert sorted(got + lost) == sorted(uris(target)), f"{current!r} -> {target!r}"
    assert methods.count("minimal") > 100
    assert max_calls == 50 or methods.count("replace") > 100


def test_runs_groups_consecutive_positions():
    assert snapshots._runs([0, 1, 2, 5, 7, 8]) == [[0, 1, 2], [5], [7, 8]]
    assert snapshots._runs([]) == []


# --- Storage ------------------------------------------------------------------


def record_if_changed(names_: str, now: datetime, playlist_id: str = "playlist") -> str | None:
    return snapshots.record_if_changed(playlist_id, "My playlist", tracks(names_), now)


def stored(playlist_id: str = "playlist") -> dict | None:
    return next((p for p in snapshots.list_playlists() if p["id"] == playlist_id), None)


def taken_days(playlist_id: str = "playlist") -> list[str]:
    return [s["taken_at"][:10] for s in stored(playlist_id)["snapshots"]]


def test_record_if_changed():
    assert record_if_changed("a b", day(0)) == "new"

    assert record_if_changed("a b", day(1)) is None
    assert taken_days() == ["2026-01-01"]
    assert stored()["last_seen"] == "2026-01-02T00:00:00Z"

    assert record_if_changed("a b c", day(2)) == "changed"
    assert record_if_changed("b a c", day(3)) == "changed"
    assert taken_days() == ["2026-01-04", "2026-01-03", "2026-01-01"]


def test_prune_goes_by_when_a_snapshot_was_replaced():
    record_if_changed("a", day(0))
    record_if_changed("b", day(50))
    first = stored()["snapshots"][-1]["id"]

    assert snapshots.prune(day(140)) == 0  # replaced exactly 90 days ago
    record_if_changed("b", day(141))
    assert snapshots.prune(day(141)) == 1
    assert taken_days() == ["2026-02-20"]
    assert snapshots.load_snapshot("playlist", first) is None
    assert not snapshots._snapshot_path("playlist", first).exists()


def test_prune_keeps_the_latest_snapshot_of_a_playlist_still_seen():
    record_if_changed("a", day(0))
    record_if_changed("a", day(1000))
    assert snapshots.prune(day(1000)) == 0
    assert taken_days() == ["2026-01-01"]


def test_prune_forgets_a_playlist_90_days_after_it_was_last_seen():
    record_if_changed("a", day(0), "gone")
    record_if_changed("a", day(10), "gone")
    record_if_changed("a", day(0), "kept")
    record_if_changed("a", day(101), "kept")

    assert snapshots.prune(day(100)) == 0
    assert snapshots.prune(day(101)) == 1
    assert stored("gone") is None
    assert not (snapshots.SNAPSHOT_DIR / "gone").exists()
    assert stored("kept") is not None


def test_a_recorded_snapshot_reads_back():
    entry = snapshots.record("playlist", "My playlist", tracks("b a local1"), "pre_rollback", day(0))
    snapshot = snapshots.load_snapshot("playlist", entry["id"])
    assert (snapshot["id"], snapshot["name"], snapshot["reason"]) == (entry["id"], "My playlist", "pre_rollback")
    assert (snapshot["taken_at"], snapshot["track_count"]) == ("2026-01-01T00:00:00Z", 3)
    assert snapshot["tracks"] == [
        {
            "uri": f"spotify:track:{name}",
            "name": name,
            "artists": "Artist",
            "album": "Album",
            "added_at": "2024-01-01T00:00:00Z",
            "is_local": is_local,
        }
        for name, is_local in [("b", False), ("a", False), ("local1", True)]
    ]


def test_list_playlists_puts_liked_songs_first_then_sorts_by_name():
    for playlist_id, name in [("1", "beta"), ("2", "Alpha"), (snapshots.LIKED_SONGS_ID, "Liked Songs")]:
        snapshots.record(playlist_id, name, tracks("a"), "daily", day(0))
    assert [p["name"] for p in snapshots.list_playlists()] == ["Liked Songs", "Alpha", "beta"]


def test_load_snapshot_only_reads_ids_in_the_index(data_dir):
    entry = snapshots.record("playlist", "My playlist", tracks("a"), "daily", day(0))
    # A real file, but not one the index knows about.
    snapshots._snapshot_path("playlist", "stray").write_text('{"tracks": []}')
    (data_dir / "secret.json").write_text('{"tracks": []}')

    assert snapshots.load_snapshot("playlist", "stray") is None
    assert snapshots.load_snapshot("other", entry["id"]) is None
    assert snapshots.load_snapshot("playlist", "../../secret") is None
    assert snapshots.load_snapshot("..", "secret") is None
