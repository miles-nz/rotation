"""The views of how a listen-through is going that need a little working out:
albums, and the plays since the start. (The simpler ones are built in the
routes.) Each takes the run, and what run.progress / run.activity worked out."""

from __future__ import annotations

from listen_through import run as run_module

# Albums are sorted these ways: key -> (label, sort key for an album row).
ALBUM_SORTS = {
    "highest": ("Highest % heard", lambda a: (-a["share"], -a["heard"], a["name"].casefold())),
    "lowest": ("Lowest % heard", lambda a: (a["share"], -a["total"], a["name"].casefold())),
    "fewest_left": ("Fewest left", lambda a: (a["left"], -a["share"], a["name"].casefold())),
    "most_heard": ("Most heard", lambda a: (-a["heard"], -a["share"], a["name"].casefold())),
    "recent": ("Heard most recently", lambda a: (-a["last_heard"], a["name"].casefold())),
    "name": ("Name", lambda a: (a["name"].casefold(), a["artist"].casefold())),
}


def albums(run: dict, state: dict, album_ids: dict[str, str] | None = None) -> list[dict]:
    """The albums with at least one song heard, each as {"name", "artist",
    "total", "heard", "skipped", "unavailable", "left", "share", "last_heard",
    "first_index"} - share being the part of the album's songs *in the
    order* that have been heard. album_ids maps a song's uri to the id of its
    album, so albums of the same name don't run together; without one, an
    album is its name and the song's first artist."""
    album_ids = album_ids or {}
    skipped, unavailable = set(state["skipped"]), set(state["unavailable"])
    groups: dict[object, dict] = {}
    for i, song in enumerate(run["songs"]):
        if not song.get("album"):
            continue  # a local file, say
        names = song.get("artist_names") or [song.get("artists") or ""]
        key = album_ids.get(song["uri"]) or (run_module._fold(song["album"]), run_module._fold(names[0]))
        group = groups.setdefault(
            key,
            {
                "name": song["album"],
                "artist": names[0],
                "artists": {run_module._fold(names[0])},
                "total": 0,
                "heard": 0,
                "skipped": 0,
                "unavailable": 0,
                "last_heard": 0,
                "first_index": i,
            },
        )
        group["artists"].add(run_module._fold(names[0]))
        group["total"] += 1
        heard_at = state["heard"].get(song["uri"])
        if heard_at:
            group["heard"] += 1
            group["last_heard"] = max(group["last_heard"], heard_at)
        elif i in skipped:
            group["skipped"] += 1
        elif i in unavailable:
            group["unavailable"] += 1
    rows = []
    for group in groups.values():
        if not group["heard"]:
            continue
        if len(group.pop("artists")) > 1:
            group["artist"] = "Various artists"
        group["left"] = group["total"] - group["heard"] - group["skipped"] - group["unavailable"]
        group["share"] = group["heard"] / group["total"]
        rows.append(group)
    return rows


def plays(run: dict, events: dict) -> list[dict]:
    """Every play since the start, newest first, as {"artists", "name",
    "album", "timestamp", "group", "how"} - group "in" for a song played in
    order (give or take a few passed over), "out" for one played ahead, gone
    back to or played again, "outside" for one that isn't in the order at all.
    "how" says which, and "position" is the song's place in the order."""
    songs = run["songs"]
    rows = []
    for event in events["order"]:
        song = songs[event["index"]]
        if event["kind"] == "again":
            group, how = "out", "played again"
        elif event["kind"] == "back":
            group, how = "out", "went back to a skipped song"
        elif event["ahead"] >= run_module.JUMP_MIN:
            group = "out"
            how = f"{event['ahead']:,}{'+' if event['ahead'] >= run_module.JUMP_SCAN else ''} songs ahead"
        else:
            group, how = "in", "in order"
        rows.append(
            {
                "artists": song["artists"],
                "name": song["name"],
                "album": song["album"],
                "timestamp": event["timestamp"],
                "group": group,
                "how": how,
                "position": event["index"] + 1,
            }
        )
    for scrobble in events["outside"]:
        rows.append(
            {
                "artists": scrobble["artist"],
                "name": scrobble["name"],
                "album": scrobble.get("album") or "",
                "timestamp": scrobble["timestamp"],
                "group": "outside",
                "how": "not in the order",
                "position": None,
            }
        )
    rows.sort(key=lambda row: -row["timestamp"])
    return rows


def days(events: dict) -> list[list[int]]:
    """Every play since the start as [unix seconds, kind] for the per-day
    page to count by day in the browser's own timezone: kind 0 a song heard
    for the first time, 1 a song played again, 2 a song outside the order."""
    found = [[e["timestamp"], 1 if e["kind"] == "again" else 0] for e in events["order"]]
    found += [[s["timestamp"], 2] for s in events["outside"]]
    found.sort()
    return found
