"""Playlist Diff."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import playlists.diff_snoozes as diff_snoozes_module
import playlists.playlist_diff as playlist_diff_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, needs_spotify

bp = Blueprint("playlist_diff", __name__)

_diff_job = new_job("diff", ["playlists.playlist_diff", __name__])


def _run_playlist_diff_scan(source_ids: list[str], target_ids: list[str]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return playlist_diff_module.find_missing(
            sp, source_ids, target_ids, cancel_check=cancel_check
        )

    return target


@bp.route("/playlist-diff")
def picker():
    if not credentials_configured():
        return render_template("playlist_diff.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_diff.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=default_preferences("playlist_diff", sp),
        snoozes=diff_snoozes_module.list_active() if sp is not None else [],
    )


@bp.route("/playlist-diff/unsnooze", methods=["POST"])
@needs_spotify()
def unsnooze(sp):
    # uri as a form field rather than in the path - Spotify uris contain colons.
    uri = request.form.get("uri")
    if uri:
        diff_snoozes_module.unsnooze(uri)
    return redirect(url_for("playlist_diff.picker"))


@bp.route("/playlist-diff/scan")
@needs_spotify()
def scan(sp):
    source_ids = request.args.getlist("source_id")
    target_ids = request.args.getlist("target_id")
    if not source_ids or not target_ids:
        return redirect(url_for("playlist_diff.picker"))

    return start_job(
        _diff_job,
        _run_playlist_diff_scan(source_ids, target_ids),
        result_url=url_for("playlist_diff.scan_result"),
        back_url=url_for("playlist_diff.picker"),
        heading="Scanning playlists…",
        description="Reading your playlists to find missing tracks. This can take a few minutes for large libraries.",
    )


@bp.route("/playlist-diff/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _diff_job.result
    if result is None:
        return results_gone("playlist_diff.picker")

    return render_template(
        "playlist_diff_result.html",
        missing=result["missing"],
        targets=result["targets"],
    )


@bp.route("/playlist-diff/add", methods=["POST"])
@needs_spotify()
def add(sp):
    result = _diff_job.result
    if result is None:
        return results_gone("playlist_diff.picker")

    additions = playlist_diff_module.additions_from_form(result, request.form)

    added_counts = playlist_diff_module.add_to_playlists(sp, additions)
    snoozed = diff_snoozes_module.snooze(playlist_diff_module.snoozes_from_form(result, request.form))
    targets_by_id = {t["id"]: t["name"] for t in result["targets"]}
    added_summary = [
        {"id": pid, "name": targets_by_id[pid], "added": counts["added"], "local_skipped": counts["local_skipped"]}
        for pid, counts in added_counts.items()
    ]
    _diff_job.result = None

    return render_template(
        "playlist_diff_done.html",
        added_summary=added_summary,
        snoozed=snoozed,
        snooze_days=diff_snoozes_module.SNOOZE_DAYS,
    )
