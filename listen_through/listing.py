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

    The song list is built twice: first without the songs joined pairs add
    (which pairs apply depends on what's in the list), then with them."""
    swapped = swaps_module.approved_tracks()
    version = (swaps_module.stamp(), transitions_module.stamp())
    base = songs_module.view(pool, state, swapped, None, version)
    pairs = transitions_module.current(transitions_module.load(), state["links"], base["songs"])
    extras = transitions_module.missing_songs(pairs)
    final = songs_module.view(
        pool, state, swapped, extras, version + (json.dumps(sorted(state["links"].items())),)
    )
    return {"view": final, "pairs": pairs, "chains": transitions_module.chains(pairs)}
