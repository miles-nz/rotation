"""Old Songs on Repeat.

The songs played most in a year (the current one by default) that were
released before it, so the older songs that keep coming back can be added
to a playlist. Plays come from the local scrobble history. Manual only,
not a Cascade step."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import core.local_year as local_year
import lastfm.old_songs as old_songs_module
from spotify.spotify_client import get_authenticated_client
from web.add_to_playlist import add_ticked_results
from web.jobs import HISTORY_NOTE, new_job, results_gone, start_job
from web.login_check import credentials_configured, lastfm_configured, needs_spotify

bp = Blueprint("old_songs", __name__)

_old_songs_job = new_job(
    "old-songs",
    [
        "lastfm.old_songs",
        "lastfm.forgotten_favourites",
        "lastfm.most_played",
        "lastfm.scrobble_history",
        "playlists.playlist_cache",
        __name__,
    ]
)


def _run_old_songs_scan(year: int, count: int, min_plays: int | None, discovered_only: bool):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = old_songs_module.find_old_songs(
            sp, year, count, min_plays, discovered_only, cancel_check=cancel_check
        )
        return {
            "year": year,
            "count": count,
            "min_plays": min_plays,
            "discovered_only": discovered_only,
            **result,
        }

    return target


@bp.route("/old-songs")
def picker():
    if not credentials_configured():
        return render_template("old_songs.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "old_songs.html",
        needs_credentials=False,
        needs_lastfm=not lastfm_configured(),
        logged_in=sp is not None,
        current_year=local_year.current_year(),
        max_results=old_songs_module.MAX_RESULTS,
    )


@bp.route("/old-songs/scan")
@needs_spotify(lastfm=True)
def scan(sp):
    year = request.args.get("year", type=int)
    count = request.args.get("count", type=int)
    min_plays = request.args.get("min_plays", type=int)
    discovered_only = request.args.get("discovered_only") == "1"
    current_year = local_year.current_year()
    if (
        not year
        or not count
        or not 1970 <= year <= current_year
        or not 1 <= count <= old_songs_module.MAX_RESULTS
        or (min_plays is not None and min_plays < 1)
    ):
        return redirect(url_for("old_songs.picker"))

    return start_job(
        _old_songs_job,
        _run_old_songs_scan(year, count, min_plays, discovered_only),
        result_url=url_for("old_songs.scan_result"),
        back_url=url_for("old_songs.picker"),
        heading="Looking for old songs on repeat…",
        description="Reading Last.fm and checking release years on Spotify. " + HISTORY_NOTE,
    )


@bp.route("/old-songs/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _old_songs_job.result
    if result is None:
        return results_gone("old_songs.picker")

    return render_template(
        "old_songs_result.html",
        results=result["results"],
        unmatched=result["unmatched"],
        truncated=result["truncated"],
        scanned_count=result["scanned_count"],
        year=result["year"],
        count=result["count"],
        min_plays=result["min_plays"],
        discovered_only=result["discovered_only"],
    )


@bp.route("/old-songs/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    result = _old_songs_job.result
    if result is None:
        return results_gone("old_songs.picker")

    return add_ticked_results(sp, _old_songs_job, "old_songs.scan_result", back="old_songs.picker")
