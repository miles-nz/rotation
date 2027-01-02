"""Playlist Filter."""

from __future__ import annotations

import logging

from flask import Blueprint, redirect, render_template, request, url_for

import core.local_year as local_year
import playlists.filter_ignores as filter_ignores_module
import playlists.playlist_filter as playlist_filter_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, needs_spotify

logger = logging.getLogger(__name__)

bp = Blueprint("playlist_filter", __name__)

_filter_job = new_job("filter", ["playlists.playlist_filter", __name__])


def _run_playlist_filter_scan(
    playlist_ids: list[str],
    criteria: list[dict],
    destination: dict,
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        resolved = playlist_filter_module.resolve_destination(sp, destination)
        matches = playlist_filter_module.find_matches(
            sp, playlist_ids, criteria, cancel_check=cancel_check
        )

        already_in_destination = 0
        similar_versions: dict = {}
        if resolved["destination_mode"] == "existing":
            logger.info(
                "fetching destination playlist '%s'", resolved["destination_playlist_name"]
            )
            destination_tracks = playlist_filter_module.get_playlist_track_details(
                sp, resolved["destination_playlist_id"], cancel_check=cancel_check
            )
            existing_uris = {t["uri"] for t in destination_tracks}
            before_count = len(matches)
            matches = playlist_filter_module.exclude_existing(matches, existing_uris)
            already_in_destination = before_count - len(matches)
            similar_versions = playlist_filter_module.find_similar_versions(
                matches, destination_tracks
            )

        return filter_ignores_module.apply_to_scan(
            {
                "matches": matches,
                "already_in_destination": already_in_destination,
                "similar_versions": similar_versions,
                **resolved,
            }
        )

    return target


@bp.route("/playlist-filter")
def picker():
    if not credentials_configured():
        return render_template("playlist_filter.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_filter.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=default_preferences("playlist_filter", sp),
        field_operators=playlist_filter_module.FIELD_OPERATORS,
        current_year=local_year.current_year(),
        filter_ignores=filter_ignores_module.list_active() if sp is not None else [],
    )


@bp.route("/playlist-filter/scan")
@needs_spotify()
def scan(sp):
    playlist_ids = request.args.getlist("playlist_id")
    fields = request.args.getlist("field")
    operators = request.args.getlist("operator")
    values = request.args.getlist("value")
    value2s = request.args.getlist("value2")
    destination_mode = request.args.get("destination_mode")
    destination_playlist_id = request.args.get("destination_playlist_id")
    destination_playlist_name = request.args.get("destination_playlist_name")
    destination_name = request.args.get("destination_name")

    if (
        not playlist_ids
        or not fields
        or len(fields) != len(operators)
        or len(fields) != len(values)
        or len(fields) != len(value2s)
        or any(not v for v in values)
    ):
        return redirect(url_for("playlist_filter.picker"))
    if destination_mode == "existing" and not destination_playlist_id:
        return redirect(url_for("playlist_filter.picker"))
    if destination_mode == "new" and not destination_name:
        return redirect(url_for("playlist_filter.picker"))

    criteria = [
        {"field": f, "operator": o, "value": v, "value2": v2 or None}
        for f, o, v, v2 in zip(fields, operators, values, value2s)
    ]

    destination = {
        "destination_mode": destination_mode,
        "destination_playlist_id": destination_playlist_id,
        "destination_playlist_name": destination_playlist_name,
        "destination_name": destination_name,
    }
    return start_job(
        _filter_job,
        _run_playlist_filter_scan(playlist_ids, criteria, destination),
        result_url=url_for("playlist_filter.scan_result"),
        back_url=url_for("playlist_filter.picker"),
        heading="Scanning playlists…",
        description="Reading your playlists to find matching tracks. This can take a few minutes for large libraries.",
    )


@bp.route("/playlist-filter/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _filter_job.result
    if result is None:
        return results_gone("playlist_filter.picker")

    destination_label = (
        result["destination_name"]
        if result["destination_mode"] == "new"
        else result["destination_playlist_name"]
    )

    return render_template(
        "playlist_filter_result.html",
        matches=result["matches"],
        destination_label=destination_label,
        destination_mode=result["destination_mode"],
        already_in_destination=result["already_in_destination"],
        ignored_count=result.get("ignored_count", 0),
        similar_versions=result.get("similar_versions", {}),
    )


@bp.route("/playlist-filter/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    result = _filter_job.result
    if result is None:
        return results_gone("playlist_filter.picker")

    ignored_count, ignored = filter_ignores_module.ignore_from_form(result, request.form)
    match_uris = {m["uri"] for m in result["matches"]} - ignored
    selected_uris = [uri for uri in request.form.getlist("track") if uri in match_uris]

    if not selected_uris:
        # "Continue without adding" - don't create an empty new playlist.
        added, skipped, local_skipped = 0, 0, 0
        playlist_id = None
        playlist_name = (
            result["destination_name"]
            if result["destination_mode"] == "new"
            else result["destination_playlist_name"]
        )
    else:
        if result["destination_mode"] == "new":
            playlist_id = playlist_filter_module.create_playlist(sp, result["destination_name"])
            playlist_name = result["destination_name"]
        else:
            playlist_id = result["destination_playlist_id"]
            playlist_name = result["destination_playlist_name"]

        added, skipped, local_skipped = playlist_filter_module.add_tracks_to_playlist(
            sp, playlist_id, selected_uris
        )
    _filter_job.result = None

    return render_template(
        "playlist_filter_done.html",
        added=added,
        skipped=skipped,
        local_skipped=local_skipped,
        ignored_count=ignored_count,
        playlist_id=playlist_id,
        playlist_name=playlist_name,
    )


@bp.route("/playlist-filter/unignore", methods=["POST"])
@needs_spotify()
def unignore(sp):
    playlist_id = request.form.get("playlist_id")
    uri = request.form.get("uri")
    if playlist_id and uri:
        filter_ignores_module.unignore(playlist_id, uri)
    return redirect(url_for("playlist_filter.picker"))
