"""Playlist Cleanup."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import playlists.playlist_cache as playlist_cache_module
import playlists.playlist_cleanup as playlist_cleanup_module
import playlists.playlist_filter as playlist_filter_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, needs_spotify

bp = Blueprint("playlist_cleanup", __name__)

_cleanup_job = new_job("cleanup", ["playlists.playlist_cleanup", __name__])


def _run_playlist_cleanup_scan(
    playlist_id: str, field: str, operator: str, value: str, value2: str | None
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        playlist = playlist_cache_module.get_playlist(sp, playlist_id, cancel_check)
        playlist_filter_module.attach_genres(
            sp, playlist["tracks"], [{"field": field}], cancel_check
        )
        removals = playlist_cleanup_module.find_removals_from_tracks(
            playlist["name"], playlist["tracks"], field, operator, value, value2
        )
        return {
            "playlist_id": playlist_id,
            "playlist_name": playlist["name"],
            "removals": removals,
        }

    return target


@bp.route("/playlist-cleanup")
def picker():
    if not credentials_configured():
        return render_template("playlist_cleanup.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_cleanup.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=default_preferences("playlist_cleanup", sp),
        field_operators=playlist_cleanup_module.FIELD_OPERATORS,
    )


@bp.route("/playlist-cleanup/scan")
@needs_spotify()
def scan(sp):
    playlist_id = request.args.get("playlist_id")
    field = request.args.get("field")
    operator = request.args.get("operator")
    value = request.args.get("value")
    value2 = request.args.get("value2")

    if not playlist_id or not field or not operator or not value:
        return redirect(url_for("playlist_cleanup.picker"))

    return start_job(
        _cleanup_job,
        _run_playlist_cleanup_scan(playlist_id, field, operator, value, value2),
        result_url=url_for("playlist_cleanup.scan_result"),
        back_url=url_for("playlist_cleanup.picker"),
        heading="Scanning playlist…",
        description="Reading the playlist to find tracks to remove. This can take a few minutes for large playlists.",
    )


@bp.route("/playlist-cleanup/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _cleanup_job.result
    if result is None:
        return results_gone("playlist_cleanup.picker")

    return render_template(
        "playlist_cleanup_result.html",
        playlist_name=result["playlist_name"],
        removals=result["removals"],
    )


@bp.route("/playlist-cleanup/remove", methods=["POST"])
@needs_spotify()
def remove(sp):
    result = _cleanup_job.result
    if result is None:
        return results_gone("playlist_cleanup.picker")

    removal_uris = {r["uri"] for r in result["removals"]}
    selected_uris = [uri for uri in request.form.getlist("track") if uri in removal_uris]

    history_id = playlist_cleanup_module.remove_tracks(sp, result["playlist_id"], selected_uris)
    playlist_name = result["playlist_name"]
    _cleanup_job.result = None

    return render_template(
        "playlist_cleanup_done.html",
        removed=len(selected_uris),
        playlist_id=result["playlist_id"],
        playlist_name=playlist_name,
        history_id=history_id,
    )
