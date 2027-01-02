"""What Listen Through's pages share."""

from __future__ import annotations

import re

from flask import url_for

import listen_through.songs as listen_songs_module
import listen_through.store as listen_store_module
from web.jobs import new_job, start_job

listen_job = new_job(
    "listen",
    [
        "listen_through.songs",
        "listen_through.swaps",
        "listen_through.transitions",
        "listen_through.run",
        "playlists.playlist_cache",
        "lastfm.scrobble_history",
        __name__,
    ]
)

LISTEN_PAGE_SIZE = 100


def listen_ready():
    """(pool, state) once there's a song list to work on, else None."""
    pool = listen_songs_module.load_pool()
    return (pool, listen_store_module.load()) if pool else None


def start_listen_job(target, heading: str, description: str):
    return start_job(
        listen_job,
        target,
        result_url=url_for("listen_through.job_result"),
        back_url=url_for("listen_through.page"),
        heading=heading,
        description=description,
    )


SPOTIFY_TRACK_ID = re.compile(r"track[/:]([A-Za-z0-9]{22})(?![A-Za-z0-9])|^([A-Za-z0-9]{22})$")


def listen_sort_key(track: dict):
    artists = (track.get("artists") or "").casefold()
    if artists.startswith("the "):
        artists = artists[4:]
    return (artists, (track.get("album") or "").casefold(), track.get("disc_number") or 0, track.get("track_number") or 0)
