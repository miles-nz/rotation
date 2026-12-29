from __future__ import annotations

import json
import logging
import os
import threading

import listen_through.run as listen_run_module
from core.paths import DATA_DIR

logger = logging.getLogger(__name__)

# Facts about songs, for the full-screen view. They're only ever the ones
# added on the Song Facts page: the app never looks any up. On the volume via
# DATA_DIR so they survive redeploys, and gitignored, as they show which songs
# you like.
#
# A list of {"title", "artist", "facts": [str, ...]}, where artist is the
# song's first one. They show for every release of the song, matched the same
# way as its plays are (see listen_through.run).
FACTS_PATH = DATA_DIR / "song_facts.json"

# About as much as can be read from across a room, and fits in either layout.
MAX_FACT_LENGTH = 240
MAX_NAME_LENGTH = 300

_lock = threading.Lock()


def _read_strict() -> list[dict]:
    if not FACTS_PATH.exists():
        return []
    songs = json.loads(FACTS_PATH.read_text())
    if not isinstance(songs, list):
        raise ValueError("song facts file isn't a list")
    return songs


def _read() -> list[dict]:
    try:
        return _read_strict()
    except (ValueError, OSError):
        logger.warning("song facts file unreadable, showing none", exc_info=True)
        return []


def _read_to_change() -> list[dict]:
    """Like _read, but an unreadable file is kept under another name, so
    saving doesn't replace it."""
    try:
        return _read_strict()
    except (ValueError, OSError):
        bad = FACTS_PATH.with_name(FACTS_PATH.name + ".unreadable")
        logger.warning("song facts file unreadable, moving it to %s and starting fresh", bad, exc_info=True)
        os.replace(FACTS_PATH, bad)
        return []


def _write(songs: list[dict]) -> None:
    tmp = FACTS_PATH.with_name(FACTS_PATH.name + ".tmp")
    tmp.write_text(json.dumps(songs, ensure_ascii=False, indent=1))
    os.replace(tmp, FACTS_PATH)


def _find(songs: list[dict], title: str, artist: str) -> dict | None:
    key = listen_run_module._key(artist, title)
    return next((s for s in songs if listen_run_module._key(s["artist"], s["title"]) == key), None)


def _clean(title: str, artist: str, facts: list[str]) -> tuple[str, str, list[str]]:
    title, artist = " ".join(title.split()), " ".join(artist.split())
    if not title or not artist:
        raise ValueError("Give the song's title and its artist.")
    if max(len(title), len(artist)) > MAX_NAME_LENGTH:
        raise ValueError("That title or artist is too long.")
    # Without repeats, in the order they were given.
    cleaned = list(dict.fromkeys(fact for line in facts if (fact := " ".join(line.split()))))
    for fact in cleaned:
        if len(fact) > MAX_FACT_LENGTH:
            raise ValueError(
                f"Facts can be up to {MAX_FACT_LENGTH} characters. This one, for {title}, has {len(fact)}: “{fact[:60]}…”"
            )
    return title, artist, cleaned


def list_songs() -> list[dict]:
    """Every song with facts, by artist and then title."""
    return sorted(_read(), key=lambda s: (s["artist"].casefold(), s["title"].casefold()))


def for_song(track: dict) -> list[str]:
    """The facts about a song (see playlist_cache.track_dict), on any release."""
    keys = set(listen_run_module._keys(track))
    return [
        fact
        for song in _read()
        if listen_run_module._key(song["artist"], song["title"]) in keys
        for fact in song["facts"]
    ]


def add(entries: list[tuple[str, str, list[str]]]) -> int:
    """Adds facts to songs, given as (title, artist, facts), after any they
    already have. Returns how many were new. Raises ValueError, adding
    nothing, if any of them can't be used."""
    cleaned = [_clean(*entry) for entry in entries]
    for title, _, facts in cleaned:
        if not facts:
            raise ValueError(f"There are no facts for {title}.")
    added = 0
    with _lock:
        songs = _read_to_change()
        for title, artist, facts in cleaned:
            song = _find(songs, title, artist)
            if song is None:
                song = {"title": title, "artist": artist, "facts": []}
                songs.append(song)
            new = [fact for fact in facts if fact not in song["facts"]]
            song["facts"] += new
            added += len(new)
        if added:
            _write(songs)
    return added


def replace(title: str, artist: str, facts: list[str]) -> None:
    """Makes these a song's only facts. With none, the song is removed."""
    title, artist, facts = _clean(title, artist, facts)
    with _lock:
        songs = _read_to_change()
        song = _find(songs, title, artist)
        if song is None:
            if not facts:
                return
            songs.append({"title": title, "artist": artist, "facts": facts})
        elif facts:
            song["facts"] = facts
        else:
            songs.remove(song)
        _write(songs)


def parse(text: str) -> list[tuple[str, str, list[str]]]:
    """Reads facts about several songs, for add. Each song is a line with its
    title and artist, "Title | Artist", then a line for each fact, with a
    blank line before the next song."""
    entries: list[tuple[str, str, list[str]]] = []
    starting = True
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            starting = True
        elif starting:
            title, bar, artist = line.rpartition("|")
            if not bar or not title.strip() or not artist.strip():
                raise ValueError(f"Line {number} should be a song, like “Title | Artist”: “{line[:60]}”")
            entries.append((title, artist, []))
            starting = False
        else:
            entries[-1][2].append(line)
    if not entries:
        raise ValueError("There's nothing to add yet.")
    return entries
