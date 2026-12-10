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
    return {"playlist_ids": [], "liked": False, "artists": [], "picks": {}, "links": {}, "added": []}


def load() -> dict:
    """The saved choices: {"playlist_ids": [...], "liked": bool, "artists":
    [display names], "picks": {song key: bool}, "links": {pair id: answer},
    "added": [songs added to the list by hand]}."""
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


def add_song(track: dict, replaces: str | None = None) -> dict:
    """Adds a song to the list by hand; replaces is the URI of the same song
    from another release, taken off the added songs if it's there."""

    def change(state: dict) -> None:
        state["added"] = [t for t in state["added"] if t["uri"] != replaces]
        if track["uri"] not in {t["uri"] for t in state["added"]}:
            state["added"].append(track)

    return _update(change)


def remove_song(uri: str, clear_links: bool = True) -> dict:
    """Takes a song added by hand back out, with any answers about pairs it's
    in unless clear_links is False (for a song that stays in the list
    anyway, being in a source playlist)."""

    def change(state: dict) -> None:
        state["added"] = [t for t in state["added"] if t["uri"] != uri]
        if clear_links:
            track_id = uri.split(":")[-1]
            for pair in [p for p in state["links"] if track_id in p.split(">")]:
                del state["links"][pair]

    return _update(change)
