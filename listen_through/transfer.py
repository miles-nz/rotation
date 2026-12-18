from __future__ import annotations

import json

import listen_through.run as run_module
import listen_through.songs as songs_module
import listen_through.store as store
import listen_through.swaps as swaps_module
import listen_through.transitions as transitions_module

# Moving the Listen Through setup between copies of the app (say from a local
# run to Railway, which each keep their own files): the saved choices, the
# suggested local-file swaps with their answers, and the suggested transitions.
# The song list itself isn't included - it's read again from Spotify by
# building it on the other copy. A listen-through under way is included
# (its order and what's been put back), so the file is also a backup of it:
# progress comes from your scrobbles, so the order is all that's needed.

KIND = "rotation-listen-through"
VERSION = 1


def export() -> dict:
    return {
        "kind": KIND,
        "version": VERSION,
        "exported_at": songs_module.now(),
        "settings": store.load(),
        "swaps": swaps_module.load(),
        "pairs": transitions_module.load(),
        "run": run_module.load(),
    }


def parse(raw: bytes) -> dict:
    """The export in raw, checked enough to be safe to save; raises ValueError
    saying what's wrong."""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("that file isn't JSON.") from None
    if not isinstance(data, dict) or data.get("kind") != KIND:
        raise ValueError("that isn't a Listen Through export.")
    if data.get("version") != VERSION:
        raise ValueError("that export is from a different version of Rotation.")
    settings = data.get("settings")
    if not (
        isinstance(settings, dict)
        and isinstance(settings.get("playlist_ids"), list)
        and isinstance(settings.get("artists"), list)
        and isinstance(settings.get("picks"), dict)
        and isinstance(settings.get("links", {}), dict)
        and isinstance(settings.get("added", []), list)
    ):
        raise ValueError("the settings in that export are incomplete.")
    if not isinstance(data.get("swaps"), dict):
        raise ValueError("the local file swaps in that export are missing.")
    pairs = data.get("pairs")
    if pairs is not None and not (isinstance(pairs, dict) and isinstance(pairs.get("pairs"), list)):
        raise ValueError("the transitions in that export are unreadable.")
    run = data.get("run")
    if run is not None and not (
        isinstance(run, dict)
        and isinstance(run.get("songs"), list)
        and all(isinstance(t, dict) and isinstance(t.get("uri"), str) and "unit" in t for t in run["songs"])
        and isinstance(run.get("started_at"), int)
        and isinstance(run.get("playlist_id"), str)
        and isinstance(run.get("put_back", []), list)
        and isinstance(run.get("marked_played", {}), dict)
        and isinstance(run.get("unavailable", []), list)
        and isinstance(run.get("checked", []), list)
    ):
        raise ValueError("the listen-through in that export is unreadable.")
    return data


def restore(data: dict) -> dict:
    """Replaces this copy's setup with the parsed export. Returns counts for a
    message."""
    store.replace(data["settings"])
    swaps_module.replace(data["swaps"])
    transitions_module.replace(data["pairs"])
    if data.get("run") is not None:
        run_module.replace(data["run"])
    settings = store.load()
    return {
        "playlists": len(settings["playlist_ids"]),
        "liked": settings["liked"],
        "artists": len(settings["artists"]),
        "picks": len(settings["picks"]),
        "swaps": len(data["swaps"]),
        "pairs": len(data["pairs"]["pairs"]) if data["pairs"] else 0,
        "links": len(settings["links"]),
        "added": len(settings["added"]),
        "run": data.get("run"),
    }
