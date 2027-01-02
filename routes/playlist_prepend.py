"""Playlist Prepend."""

from __future__ import annotations

import logging

from flask import Blueprint, redirect, render_template, request, url_for

import playlists.playlist_cleanup as playlist_cleanup_module
import playlists.playlist_prepend as playlist_prepend_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, needs_spotify

logger = logging.getLogger(__name__)

bp = Blueprint("playlist_prepend", __name__)

_prepend_job = new_job("prepend", ["playlists.playlist_prepend", __name__])


def _run_playlist_prepend_scan(source_id: str, destination_id: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return playlist_prepend_module.find_prependable(
            sp, source_id, destination_id, cancel_check=cancel_check
        )

    return target


@bp.route("/playlist-prepend")
def picker():
    if not credentials_configured():
        return render_template("playlist_prepend.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_prepend.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=default_preferences("playlist_prepend", sp),
    )


@bp.route("/playlist-prepend/scan")
@needs_spotify()
def scan(sp):
    source_id = request.args.get("source_id")
    destination_id = request.args.get("destination_id")
    if not source_id or not destination_id or source_id == destination_id:
        return redirect(url_for("playlist_prepend.picker"))

    return start_job(
        _prepend_job,
        _run_playlist_prepend_scan(source_id, destination_id),
        result_url=url_for("playlist_prepend.scan_result"),
        back_url=url_for("playlist_prepend.picker"),
        heading="Scanning playlists…",
        description="Reading both playlists to see which tracks would be new. This can take a few minutes for large libraries.",
    )


@bp.route("/playlist-prepend/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _prepend_job.result
    if result is None:
        return results_gone("playlist_prepend.picker")

    return render_template(
        "playlist_prepend_result.html",
        to_add=result["to_add"],
        duplicates=result["duplicates"],
        local_skipped=result["local_skipped"],
        source_name=result["source_name"],
        destination_name=result["destination_name"],
    )


@bp.route("/playlist-prepend/add", methods=["POST"])
@needs_spotify()
def add(sp):
    result = _prepend_job.result
    if result is None:
        return results_gone("playlist_prepend.picker")

    to_add_by_uri = {t["uri"]: t for t in result["to_add"]}
    selected_uris = [uri for uri in request.form.getlist("track") if uri in to_add_by_uri]
    track_details = [to_add_by_uri[uri] for uri in selected_uris]

    added = playlist_prepend_module.prepend_tracks_to_playlist(
        sp, result["destination_id"], selected_uris, track_details
    )

    # Only after the add has succeeded, and only the tracks that were
    # actually added (unticked, duplicate and local-file tracks stay put).
    removed = 0
    remove_error = False
    if request.form.get("remove_from_source") and selected_uris:
        try:
            playlist_cleanup_module.remove_tracks(
                sp, result["source_id"], selected_uris, source="Playlist Prepend"
            )
            removed = len(selected_uris)
        except Exception:
            logger.warning(
                "prepend: added %d track(s) but removing them from source playlist %s failed",
                added,
                result["source_id"],
                exc_info=True,
            )
            remove_error = True

    destination_name = result["destination_name"]
    source_name = result["source_name"]
    _prepend_job.result = None

    return render_template(
        "playlist_prepend_done.html",
        added=added,
        playlist_id=result["destination_id"],
        destination_name=destination_name,
        source_name=source_name,
        removed=removed,
        remove_error=remove_error,
    )
