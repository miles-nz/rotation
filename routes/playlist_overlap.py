"""Playlist Overlap.

One playlist (by default the yearly one) drawn as a band per song, each
coloured by which of a set of other playlists (by default the ranking
playlists) it's in. The colour playlists default to Ranking Check's saved
default rather than one of their own, so the ranking playlists are only
set in one place. Read-only and manual only, not a Cascade step."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import core.local_year as local_year
import playlists.playlist_overlap as playlist_overlap_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, needs_spotify

bp = Blueprint("playlist_overlap", __name__)

_overlap_job = new_job("overlap", ["playlists.playlist_overlap", "playlists.playlist_cache", __name__])


def _run_playlist_overlap(main_id: str, colour_ids: list[str]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return playlist_overlap_module.build(sp, main_id, colour_ids, cancel_check=cancel_check)

    return target


@bp.route("/playlist-overlap")
def picker():
    if not credentials_configured():
        return render_template("playlist_overlap.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_overlap.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=default_preferences("ranking_check", sp),
        max_colours=playlist_overlap_module.MAX_COLOUR_PLAYLISTS,
        current_year=local_year.current_year(),
    )


@bp.route("/playlist-overlap/scan")
@needs_spotify()
def scan(sp):
    main_id = request.args.get("main_id")
    colour_ids = list(dict.fromkeys(request.args.getlist("colour_id")))
    if (
        not main_id
        or not colour_ids
        or len(colour_ids) > playlist_overlap_module.MAX_COLOUR_PLAYLISTS
        or not all(colour_ids)
        or main_id in colour_ids
    ):
        return redirect(url_for("playlist_overlap.picker"))

    return start_job(
        _overlap_job,
        _run_playlist_overlap(main_id, colour_ids),
        result_url=url_for("playlist_overlap.scan_result"),
        back_url=url_for("playlist_overlap.picker"),
        heading="Reading your playlists…",
        description="Reading the playlist and the playlists to colour it by. Playlists that haven't changed since last time come straight from the cache.",
    )


@bp.route("/playlist-overlap/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _overlap_job.result
    if result is None:
        return results_gone("playlist_overlap.picker")
    return render_template("playlist_overlap_result.html", **result)
