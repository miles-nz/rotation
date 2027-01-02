"""Duplicate Finder."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import playlists.duplicates as duplicates_module
import playlists.not_duplicates as not_duplicates_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, needs_spotify

bp = Blueprint("duplicates", __name__)

_dup_job = new_job("dup", ["playlists.duplicates", __name__])


def _run_duplicate_scan(playlist_ids: list[str]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return duplicates_module.find_duplicates(sp, playlist_ids, cancel_check=cancel_check)

    return target


@bp.route("/duplicates")
def picker():
    if not credentials_configured():
        return render_template("duplicates.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "duplicates.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=default_preferences("duplicates", sp),
        not_duplicates=not_duplicates_module.list_active() if sp is not None else [],
    )


@bp.route("/duplicates/unmark", methods=["POST"])
@needs_spotify()
def unmark(sp):
    # key as a form field rather than in the path - it's made of Spotify
    # uris, which contain colons.
    key = request.form.get("key")
    if key:
        not_duplicates_module.unmark(key)
    return redirect(url_for("duplicates.picker"))


@bp.route("/duplicates/scan")
@needs_spotify()
def scan(sp):
    playlist_ids = request.args.getlist("playlist_id")
    if len(playlist_ids) < 2:
        return redirect(url_for("duplicates.picker"))

    return start_job(
        _dup_job,
        _run_duplicate_scan(playlist_ids),
        result_url=url_for("duplicates.scan_result"),
        back_url=url_for("duplicates.picker"),
        heading="Scanning for duplicates…",
        description="Reading your playlists to find tracks that appear in more than one. This can take a few minutes for large libraries.",
    )


@bp.route("/duplicates/scan/result")
@needs_spotify()
def scan_result(sp):
    if _dup_job.result is None:
        return results_gone("duplicates.picker")

    return render_template("duplicates_result.html", duplicates=_dup_job.result)


@bp.route("/duplicates/remove", methods=["POST"])
@needs_spotify()
def remove(sp):
    result = _dup_job.result
    if result is None:
        return results_gone("duplicates.picker")

    removals = duplicates_module.removals_from_form(result, request.form)
    history_id = duplicates_module.remove_from_playlists(sp, removals)
    marked = not_duplicates_module.mark(duplicates_module.not_duplicates_from_form(result, request.form))
    _dup_job.result = None

    return render_template(
        "duplicates_removed.html",
        removed_count=len(removals),
        history_id=history_id,
        marked_count=marked,
    )
