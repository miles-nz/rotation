"""Forgotten Favourites.

Tracks with a lot of all-time scrobbles that haven't been played in a
while, so they can be rediscovered. Separate from Most Played so its form
is just the two questions that matter here; manual only, not a Cascade
step."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import lastfm.forgotten_favourites as forgotten_favourites_module
from spotify.spotify_client import get_authenticated_client
from web.add_to_playlist import add_ticked_results
from web.jobs import HISTORY_NOTE, new_job, results_gone, start_job
from web.login_check import credentials_configured, lastfm_configured, needs_spotify

bp = Blueprint("forgotten_favourites", __name__)

_forgotten_job = new_job(
    "forgotten",
    [
        "lastfm.forgotten_favourites",
        "lastfm.most_played",
        "lastfm.scrobble_history",
        "playlists.playlist_cache",
        __name__,
    ]
)


def _run_forgotten_favourites_scan(min_plays: int, months: int):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = forgotten_favourites_module.find_forgotten_favourites(
            sp, min_plays, months, cancel_check=cancel_check
        )
        return {"min_plays": min_plays, "months": months, **result}

    return target


@bp.route("/forgotten-favourites")
def picker():
    if not credentials_configured():
        return render_template("forgotten_favourites.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "forgotten_favourites.html",
        needs_credentials=False,
        needs_lastfm=not lastfm_configured(),
        logged_in=sp is not None,
    )


@bp.route("/forgotten-favourites/scan")
@needs_spotify(lastfm=True)
def scan(sp):
    min_plays = request.args.get("min_plays", type=int)
    months = request.args.get("months", type=int)
    if not min_plays or not months or min_plays < 1 or months < 1:
        return redirect(url_for("forgotten_favourites.picker"))

    return start_job(
        _forgotten_job,
        _run_forgotten_favourites_scan(min_plays, months),
        result_url=url_for("forgotten_favourites.scan_result"),
        back_url=url_for("forgotten_favourites.picker"),
        heading="Looking for forgotten favourites…",
        description="Reading Last.fm, matching songs on Spotify and checking your library. " + HISTORY_NOTE,
    )


@bp.route("/forgotten-favourites/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _forgotten_job.result
    if result is None:
        return results_gone("forgotten_favourites.picker")

    return render_template(
        "forgotten_favourites_result.html",
        results=result["results"],
        unmatched=result["unmatched"],
        no_history_count=result["no_history_count"],
        truncated=result["truncated"],
        max_results=forgotten_favourites_module.MAX_RESULTS,
        min_plays=result["min_plays"],
        months=result["months"],
    )


@bp.route("/forgotten-favourites/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    result = _forgotten_job.result
    if result is None:
        return results_gone("forgotten_favourites.picker")

    return add_ticked_results(sp, _forgotten_job, "forgotten_favourites.scan_result", back="forgotten_favourites.picker")
