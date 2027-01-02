"""Playlist Search.

Standalone search: matches criteria across one or more playlists,
optionally excluding tracks already in other playlists (even a different
version of the same song). Intentionally not a Cascade step and doesn't
share picker/apply state with Playlist Filter, though it reuses its
generic create/add-tracks helpers same as Playlist Diff does."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import playlists.playlist_search as playlist_search_module
from spotify.spotify_client import get_authenticated_client
from web.add_to_playlist import add_ticked_results
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, needs_spotify

bp = Blueprint("playlist_search", __name__)

_search_job = new_job("search", ["playlists.playlist_search", __name__])


def _run_playlist_search_scan(
    include_playlist_ids: list[str],
    criteria: list[dict],
    exclude_playlist_ids: list[str],
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        results = playlist_search_module.search(
            sp,
            include_playlist_ids,
            criteria,
            exclude_playlist_ids=exclude_playlist_ids,
            cancel_check=cancel_check,
        )
        return {"results": results}

    return target


@bp.route("/playlist-search")
def picker():
    if not credentials_configured():
        return render_template("playlist_search.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_search.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=default_preferences("playlist_search", sp),
        field_operators=playlist_search_module.FIELD_OPERATORS,
    )


@bp.route("/playlist-search/scan")
@needs_spotify()
def scan(sp):
    playlist_ids = request.args.getlist("playlist_id")
    fields = request.args.getlist("field")
    operators = request.args.getlist("operator")
    values = request.args.getlist("value")
    value2s = request.args.getlist("value2")
    exclude_playlist_ids = request.args.getlist("exclude_playlist_id")

    if (
        not playlist_ids
        or not fields
        or len(fields) != len(operators)
        or len(fields) != len(values)
        or len(fields) != len(value2s)
        or any(not v for v in values)
    ):
        return redirect(url_for("playlist_search.picker"))

    criteria = [
        {"field": f, "operator": o, "value": v, "value2": v2 or None}
        for f, o, v, v2 in zip(fields, operators, values, value2s)
    ]

    return start_job(
        _search_job,
        _run_playlist_search_scan(playlist_ids, criteria, exclude_playlist_ids),
        result_url=url_for("playlist_search.scan_result"),
        back_url=url_for("playlist_search.picker"),
        heading="Searching playlists…",
        description="Reading your playlists to find matching tracks. This can take a few minutes for large libraries.",
    )


@bp.route("/playlist-search/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _search_job.result
    if result is None:
        return results_gone("playlist_search.picker")

    return render_template("playlist_search_result.html", results=result["results"])


@bp.route("/playlist-search/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    result = _search_job.result
    if result is None:
        return results_gone("playlist_search.picker")

    return add_ticked_results(sp, _search_job, "playlist_search.scan_result", back="playlist_search.picker")
