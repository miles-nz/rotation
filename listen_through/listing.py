from __future__ import annotations

import json

import listen_through.songs as songs_module
import listen_through.swaps as swaps_module
import listen_through.transitions as transitions_module


def current(pool: dict, state: dict) -> dict:
    """Everything the Listen Through pages show, worked out from the pool and
    every saved choice: {"view": the song list (see songs.view), "pairs":
    the suggested transitions that still apply, each with its answer,
    "chains": the joined pairs strung into runs of songs}.

    Songs added by hand are in the list from the start, kept whatever the
    artist filter says, and paired with their album neighbours.

    The song list is built twice: first without the songs joined pairs add
    (which pairs apply depends on what's in the list), then with them."""
    swapped = swaps_module.approved_tracks()
    added = state.get("added") or []
    version = (swaps_module.stamp(), transitions_module.stamp(), json.dumps([t["uri"] for t in added]))
    base = songs_module.view(pool, state, swapped, added, version)
    saved = transitions_module.with_added(transitions_module.load(), added, base["songs"])
    pairs = transitions_module.current(saved, state["links"], base["songs"])
    extras = added + transitions_module.missing_songs(pairs)
    final = songs_module.view(
        pool, state, swapped, extras, version + (json.dumps(sorted(state["links"].items())),)
    )
    return {"view": final, "pairs": pairs, "chains": transitions_module.chains(pairs)}
