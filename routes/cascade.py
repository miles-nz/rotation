"""Cascade."""

from __future__ import annotations

import json

from flask import Blueprint, flash, redirect, render_template, request, url_for
from spotipy import Spotify

import core.cascade_scheduler as cascade_scheduler
import core.local_year as local_year
import playlists.cascade as cascade_module
import playlists.playlist_filter as playlist_filter_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_cascade_steps, default_preferences
from web.jobs import new_job, start_job
from web.login_check import credentials_configured, needs_spotify
from web.track_labels import NAME_LOOKUP_THRESHOLD, track_labels

bp = Blueprint("cascade", __name__)

_cascade_job = new_job("cascade", ["playlists.playlist_cache", __name__])
_cascade_auto_job = new_job("cascade-auto", ["core.cascade_scheduler", "playlists.playlist_cache", __name__])

_cascade_run: cascade_module.CascadeRun | None = None


def _run_cascade_prefetch(run: cascade_module.CascadeRun):
    def target(cancel_check):
        global _cascade_run
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        run.prefetch(sp, cancel_check)
        # Only now, so a run that's refused or cancelled leaves the last one alone.
        _cascade_run = run

    return target


def _cascade_step_view(sp: Spotify, run: cascade_module.CascadeRun):
    """Returns (template_name, context) for the current step's result,
    reusing each function's own result template with a cascade banner and
    an apply action pointed at /cascade/step/apply."""
    step = run.current_step
    result = run.scan_current()
    step_type = step["type"]
    banner = {
        "cascade_step": run.index + 1,
        "cascade_total": len(run.steps),
        "cascade_label": cascade_module.STEP_LABELS[step_type],
        "form_action": url_for("cascade.step_apply"),
        "cancel_url": url_for("cascade.picker"),
    }

    if step_type == "duplicates":
        return "duplicates_result.html", {"duplicates": result, **banner}

    if step_type == "playlist_filter":
        destination_label = (
            result["destination_name"]
            if result["destination_mode"] == "new"
            else result["destination_playlist_name"]
        )
        return "playlist_filter_result.html", {
            "matches": result["matches"],
            "destination_label": destination_label,
            "destination_mode": result["destination_mode"],
            "already_in_destination": result["already_in_destination"],
            "ignored_count": result.get("ignored_count", 0),
            "similar_versions": result.get("similar_versions", {}),
            **banner,
        }

    if step_type == "playlist_cleanup":
        return "playlist_cleanup_result.html", {
            "playlist_name": result["playlist_name"],
            "removals": result["removals"],
            **banner,
        }

    if step_type == "playlist_diff":
        return "playlist_diff_result.html", {
            "missing": result["missing"],
            "targets": result["targets"],
            **banner,
        }

    if step_type == "sync":
        to_add, to_remove = result["to_add"], result["to_remove"]
        if len(to_add) + len(to_remove) > NAME_LOOKUP_THRESHOLD:
            return "diff.html", {
                "add_count": len(to_add),
                "remove_count": len(to_remove),
                "names_loaded": False,
                **banner,
            }
        return "diff.html", {
            "add_count": len(to_add),
            "remove_count": len(to_remove),
            "add_labels": track_labels(sp, to_add),
            "remove_labels": track_labels(sp, to_remove),
            "names_loaded": True,
            **banner,
        }

    raise ValueError(f"unknown step type {step_type!r}")


@bp.route("/cascade")
def picker():
    if not credentials_configured():
        return render_template("cascade.html", needs_credentials=True)

    sp = get_authenticated_client()
    saved_steps = default_preferences("cascade", sp) or []
    return render_template(
        "cascade.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_cascade=default_cascade_steps(sp),
        default_cascade_types=[s["type"] if isinstance(s, dict) else s for s in saved_steps],
        uses_tool_defaults=any(isinstance(s, str) for s in saved_steps),
        field_operators=playlist_filter_module.FIELD_OPERATORS,
        current_year=local_year.current_year(),
    )


def _start_cascade_run(steps: list[dict]):
    return start_job(
        _cascade_job,
        _run_cascade_prefetch(cascade_module.CascadeRun(steps)),
        result_url=url_for("cascade.step"),
        back_url=url_for("cascade.picker"),
        heading="Fetching playlists…",
        description="Reading your playlists. This can take a few minutes for large libraries.",
    )


@bp.route("/cascade/start", methods=["POST"])
@needs_spotify()
def start(sp):
    try:
        steps = json.loads(request.form.get("steps", "[]"))
    except (TypeError, ValueError):
        steps = []
    if not steps:
        return redirect(url_for("cascade.picker"))

    return _start_cascade_run(steps)


@bp.route("/cascade/start-default", methods=["POST"])
@needs_spotify()
def start_default(sp):
    """Runs the saved default Cascade as-is, from the page's read-only view.
    Converted to run-ready steps here, the same way the daily auto-scan
    does, so the page doesn't have to build each step's form first."""
    steps = cascade_scheduler.canonicalize_default_cascade(default_cascade_steps(sp) or [])
    if not steps:
        return redirect(url_for("cascade.picker"))

    return _start_cascade_run(steps)


@bp.route("/cascade/resume-auto")
@needs_spotify()
def resume_auto(sp):
    pending = cascade_scheduler.load_pending_review()
    if not pending or not pending.get("steps"):
        return redirect(url_for("cascade.picker"))

    return _start_cascade_run(pending["steps"])


@bp.route("/cascade/auto/run-now", methods=["POST"])
@needs_spotify()
def auto_run_now(sp):
    """Runs the scheduled scan now, after it failed. Anything it finds waits
    in the notifications, as if it had run on time."""
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        cascade_scheduler.scan(sp, default_cascade_steps, cancel_check)

    return start_job(
        _cascade_auto_job,
        target,
        result_url=url_for("home.notifications"),
        back_url=url_for("home.notifications"),
        heading="Scanning…",
        description="Checking every step of your default Cascade. Nothing is changed: anything it finds is there for you to review afterwards.",
    )


def _cascade_gone():
    """Like results_gone, but steps before this one may have been applied."""
    flash("The Cascade was interrupted before this step changed anything. Start it again to carry on.")
    return redirect(url_for("cascade.picker"))


@bp.route("/cascade/step")
@needs_spotify()
def step(sp):
    if _cascade_run is None:
        return _cascade_gone()
    if _cascade_run.is_done:
        return redirect(url_for("cascade.done"))

    template_name, context = _cascade_step_view(sp, _cascade_run)
    return render_template(template_name, **context)


@bp.route("/cascade/step/apply", methods=["POST"])
@needs_spotify()
def step_apply(sp):
    if _cascade_run is None:
        return _cascade_gone()

    _cascade_run.apply_current(sp, request.form)

    if _cascade_run.is_done:
        return redirect(url_for("cascade.done"))
    return redirect(url_for("cascade.step"))


@bp.route("/cascade/done")
@needs_spotify()
def done(sp):
    if _cascade_run is None:
        return redirect(url_for("cascade.picker"))

    cascade_scheduler.clear_pending_review()
    return render_template("cascade_done.html", summaries=_cascade_run.summaries)
