"""The progress page of each background job, and what it asks for while it waits."""

from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, url_for

from web.jobs import JOBS

bp = Blueprint("jobs", __name__)


@bp.route("/jobs/<name>")
def progress(name: str):
    """The progress page of whatever a job is doing, or did last."""
    job = JOBS.get(name)
    if job is None or job.page is None:
        return redirect(url_for("home.page"))
    return render_template("progress.html", **job.page)


@bp.route("/jobs/<name>/status")
def status(name: str):
    if name not in JOBS:
        return jsonify({"error": "unknown_job"}), 404
    return jsonify(JOBS[name].status())


@bp.route("/jobs/<name>/cancel", methods=["POST"])
def cancel(name: str):
    if name not in JOBS:
        return jsonify({"error": "unknown_job"}), 404
    JOBS[name].cancel()
    return jsonify({"ok": True})
