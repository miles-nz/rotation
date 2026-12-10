from __future__ import annotations

import json
import logging
import os
import threading

from core.paths import DATA_DIR

logger = logging.getLogger(__name__)

# Listen Through's saved choices: which playlists feed the song list, which
# artists are filtered down to the songs ticked, and those ticks. On disk
# (and on the volume via DATA_DIR) so it survives redeploys and is the same
# from every device. Locally this is gitignored: it holds playlist IDs.
STATE_PATH = DATA_DIR / "listen_through.json"

_lock = threading.Lock()


def _empty() -> dict:
    return {"playlist_ids": [], "liked": False, "artists": [], "picks": {}, "links": {}}


def load() -> dict:
    """The saved choices: {"playlist_ids": [...], "liked": bool, "artists":
    [display names], "picks": {song key: bool}, "links": {pair id: answer}}."""
    if not STATE_PATH.exists():
        return _empty()
    try:
        data = json.loads(STATE_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("listen through file unreadable, starting fresh", exc_info=True)
        return _empty()
    return {**_empty(), **data}


def _update(change) -> dict:
    """Applies change(state) to the saved choices and writes them back
    (write-then-rename, so a crash can't leave half a file). Returns the new
    state."""
    with _lock:
        state = load()
        change(state)
        temp = STATE_PATH.with_suffix(".tmp")
        temp.write_text(json.dumps(state))
        os.replace(temp, STATE_PATH)
        return state


def replace(new_state: dict) -> dict:
    """Swaps all the saved choices for new_state (from another copy's
    export)."""

    def change(state: dict) -> None:
        state.clear()
        state.update({**_empty(), **new_state})

    return _update(change)


def set_sources(playlist_ids: list[str], liked: bool) -> dict:
    return _update(
        lambda state: state.update(playlist_ids=list(dict.fromkeys(playlist_ids)), liked=bool(liked))
    )


def add_artist(name: str) -> dict:
    def change(state: dict) -> None:
        if name.casefold() not in {a.casefold() for a in state["artists"]}:
            state["artists"].append(name)

    return _update(change)


def remove_artist(name: str) -> dict:
    return _update(
        lambda state: state.update(artists=[a for a in state["artists"] if a.casefold() != name.casefold()])
    )


def set_picks(picks: dict[str, bool]) -> dict:
    """Sets each song key in picks ticked or not; keys not in it are left as
    they are."""
    return _update(lambda state: state["picks"].update(picks))


def set_links(answers: dict[str, str | None]) -> dict:
    """Saves the answers to suggested transitions - {pair id: "join" |
    "split" | None}, None taking an answer back."""

    def change(state: dict) -> None:
        for pair, answer in answers.items():
            if answer is None:
                state["links"].pop(pair, None)
            else:
                state["links"][pair] = answer

    return _update(change)
