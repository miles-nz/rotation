"""Snapshots.

Daily copies of every playlist you own plus Liked Songs (see
core/snapshot_scheduler.py), to see what's changed since and put tracks -
or a whole playlist - back. One background job runs the read-only
compare/"Snapshot now" work and the restore/rollback writes; its result is
tagged with "kind" so each result page only picks up its own."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import core.schedule_time as schedule_time
import core.snapshot_scheduler as snapshot_scheduler
import playlists.snapshots as snapshots_module
from spotify.spotify_client import get_authenticated_client
from web.jobs import new_job, start_job
from web.login_check import needs_spotify

bp = Blueprint("snapshots", __name__)

_snapshot_job = new_job("snapshot", ["playlists.snapshots", "playlists.playlist_cache", "core.sync", __name__])


def _run_take_snapshots():
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = snapshots_module.take_snapshots(sp, cancel_check)
        snapshot_scheduler.mark_worked()
        return {"kind": "run", **result}

    return target


def _run_snapshot_compare(playlist_id: str, snapshot_id: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return {"kind": "compare", **snapshots_module.compare(sp, playlist_id, snapshot_id, cancel_check)}

    return target


def _run_snapshot_restore(playlist_id: str, snapshot_id: str, indices: set[int]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return {"kind": "restore", **snapshots_module.restore(sp, playlist_id, snapshot_id, indices)}

    return target


def _run_snapshot_rollback(playlist_id: str, snapshot_id: str, signature: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return {"kind": "rollback", **snapshots_module.rollback(sp, playlist_id, snapshot_id, signature)}

    return target


def _snapshot_job_result(kind: str, playlist_id: str | None = None, snapshot_id: str | None = None):
    result = _snapshot_job.result
    if not result or result.get("kind") != kind:
        return None
    if playlist_id is not None and result.get("playlist_id") != playlist_id:
        return None
    if snapshot_id is not None and result["snapshot"]["id"] != snapshot_id:
        return None
    return result


def _start_snapshot_job(target, heading: str, description: str, result_url: str):
    return start_job(
        _snapshot_job,
        target,
        result_url=result_url,
        back_url=url_for("snapshots.page"),
        heading=heading,
        description=description,
    )


@bp.route("/snapshots")
@needs_spotify()
def page(sp):
    return render_template(
        "snapshots.html",
        playlists=snapshots_module.list_playlists(),
        last_run=snapshot_scheduler.read_last_run(),
        hour=schedule_time.shown(snapshot_scheduler.configured_hour())[1],
        hours_in_local=schedule_time.zone() is not None,
    )


@bp.route("/snapshots/run", methods=["POST"])
@needs_spotify()
def run_now(sp):
    return _start_snapshot_job(
        _run_take_snapshots(),
        "Taking snapshots…",
        "Checking every playlist you own plus Liked Songs, and saving a snapshot of any that changed.",
        url_for("snapshots.run_result"),
    )


@bp.route("/snapshots/run/result")
def run_result():
    result = _snapshot_job_result("run")
    if result is None:
        return redirect(url_for("snapshots.page"))
    return render_template("snapshots_run_done.html", result=result)


@bp.route("/snapshots/<playlist_id>/<snapshot_id>")
@needs_spotify()
def compare(sp, playlist_id: str, snapshot_id: str):
    if snapshots_module.load_snapshot(playlist_id, snapshot_id) is None:
        return redirect(url_for("snapshots.page"))

    return _start_snapshot_job(
        _run_snapshot_compare(playlist_id, snapshot_id),
        "Comparing with now…",
        "Reading the playlist as it is now to see what's changed since the snapshot.",
        url_for("snapshots.compare_result", playlist_id=playlist_id, snapshot_id=snapshot_id),
    )


@bp.route("/snapshots/<playlist_id>/<snapshot_id>/compare")
def compare_result(playlist_id: str, snapshot_id: str):
    result = _snapshot_job_result("compare", playlist_id, snapshot_id)
    if result is None:
        return redirect(url_for("snapshots.compare", playlist_id=playlist_id, snapshot_id=snapshot_id))

    return render_template(
        "snapshot_compare.html",
        result=result,
        liked=playlist_id == snapshots_module.LIKED_SONGS_ID,
        same_order=[t["uri"] for t in result["snapshot"]["tracks"]]
        == [t["uri"] for t in result["current_tracks"]],
    )


@bp.route("/snapshots/<playlist_id>/<snapshot_id>/restore", methods=["POST"])
@needs_spotify()
def restore(sp, playlist_id: str, snapshot_id: str):
    indices = {int(i) for i in request.form.getlist("track") if i.isdigit()}
    if not indices or snapshots_module.load_snapshot(playlist_id, snapshot_id) is None:
        return redirect(url_for("snapshots.compare_result", playlist_id=playlist_id, snapshot_id=snapshot_id))

    return _start_snapshot_job(
        _run_snapshot_restore(playlist_id, snapshot_id, indices),
        "Restoring tracks…",
        "Checking which of the selected tracks are still missing and adding them back.",
        url_for("snapshots.applied"),
    )


@bp.route("/snapshots/<playlist_id>/<snapshot_id>/rollback")
@needs_spotify()
def rollback_confirm(sp, playlist_id: str, snapshot_id: str):
    # The plan is worked out from the comparison just shown, so there's no
    # second read of the playlist here; applying it re-reads and checks
    # nothing's changed in between.
    result = _snapshot_job_result("compare", playlist_id, snapshot_id)
    if result is None:
        return redirect(url_for("snapshots.compare", playlist_id=playlist_id, snapshot_id=snapshot_id))

    plan = snapshots_module.plan_rollback(
        playlist_id, result["snapshot"]["tracks"], result["current_tracks"]
    )
    return render_template(
        "snapshot_rollback.html",
        result=result,
        plan=plan,
        liked=playlist_id == snapshots_module.LIKED_SONGS_ID,
    )


@bp.route("/snapshots/<playlist_id>/<snapshot_id>/rollback", methods=["POST"])
@needs_spotify()
def rollback(sp, playlist_id: str, snapshot_id: str):
    signature = request.form.get("signature", "")
    if not signature or snapshots_module.load_snapshot(playlist_id, snapshot_id) is None:
        return redirect(url_for("snapshots.page"))

    return _start_snapshot_job(
        _run_snapshot_rollback(playlist_id, snapshot_id, signature),
        "Rolling back…",
        "Saving a snapshot of the playlist as it is now, then rolling it back. Don't close this page.",
        url_for("snapshots.applied"),
    )


@bp.route("/snapshots/applied")
def applied():
    result = _snapshot_job_result("restore") or _snapshot_job_result("rollback")
    if result is None:
        return redirect(url_for("snapshots.page"))
    return render_template(
        "snapshot_applied.html",
        result=result,
        liked=result["playlist_id"] == snapshots_module.LIKED_SONGS_ID,
    )
