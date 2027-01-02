"""Scrobble Fixes.

Songs whose Last.fm scrobbles are filed under a single or EP although
they're on a full album. Last.fm's API can't edit scrobbles, so this keeps
the worklist (saved on the volume, so a scan on a phone is still there at a
computer) and mirrors each edit into the local history once it's done."""

from __future__ import annotations

from flask import Blueprint, flash, get_template_attribute, jsonify, redirect, render_template, request, url_for

import lastfm.scrobble_fixes as scrobble_fixes_module
from spotify.spotify_client import get_authenticated_client
from web.jobs import new_job, start_job
from web.login_check import credentials_configured, lastfm_configured

bp = Blueprint("scrobble_fixes", __name__)

_fixes_job = new_job("fixes", ["lastfm.scrobble_fixes", "lastfm.scrobble_history", __name__])


@bp.route("/scrobble-fixes")
def page():
    if not credentials_configured():
        return render_template("scrobble_fixes.html", needs_credentials=True)

    lastfm_ready = lastfm_configured()
    return render_template(
        "scrobble_fixes.html",
        needs_credentials=False,
        needs_lastfm=not lastfm_ready,
        fixes=scrobble_fixes_module.view() if lastfm_ready else None,
    )


@bp.route("/scrobble-fixes/scan")
def scan():
    if not credentials_configured() or not lastfm_configured():
        return redirect(url_for("scrobble_fixes.page"))

    # "Saved lookups only" makes no Spotify calls, so it needs no Spotify login.
    cache_only = request.args.get("cached") == "1"
    if not cache_only and get_authenticated_client() is None:
        return redirect(url_for("login.login"))

    def target(cancel_check):
        sp = None if cache_only else get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return scrobble_fixes_module.scan(sp, cancel_check, cache_only=cache_only)

    return start_job(
        _fixes_job,
        target,
        result_url=url_for("scrobble_fixes.job_result"),
        back_url=url_for("scrobble_fixes.page"),
        heading="Looking for scrobbles to fix…",
        description=(
            "Checking saved Spotify lookups. This makes no new Spotify requests."
            if cache_only
            else "Checking Spotify for singles on albums you've mostly played. The first run can take an hour or more. Results are saved as it goes, so it's safe to cancel."
        ),
    )


@bp.route("/scrobble-fixes/verify", methods=["POST"])
def verify():
    if not credentials_configured() or not lastfm_configured():
        return redirect(url_for("scrobble_fixes.page"))

    key = request.form.get("key", "")
    if scrobble_fixes_module.get(key) is None:
        return redirect(url_for("scrobble_fixes.page"))

    return start_job(
        _fixes_job,
        lambda cancel_check: scrobble_fixes_module.verify(key, cancel_check),
        result_url=url_for("scrobble_fixes.job_result"),
        back_url=url_for("scrobble_fixes.page"),
        heading="Checking Last.fm…",
        description="Re-reading this song's scrobbles from Last.fm to see where they're filed now. A song you've played for years can take a few minutes.",
    )


@bp.route("/scrobble-fixes/job/result")
def job_result():
    result = _fixes_job.result
    _fixes_job.result = None
    if result is not None:
        if "message" in result:
            flash(result["message"])
        else:
            note = ""
            if result.get("skipped"):
                note = f" {result['skipped']} artists have no saved Spotify lookup yet; a full scan will check them."
            flash(
                f"Found {result['found']} song{'s' if result['found'] != 1 else ''} to fix"
                f" ({result['added']} new)." + note
            )
    return redirect(url_for("scrobble_fixes.page"))


@bp.route("/scrobble-fixes/<action>", methods=["POST"])
def action(action):
    handlers = {
        "mark-fixed": scrobble_fixes_module.mark_fixed,
        "dismiss": scrobble_fixes_module.dismiss,
        "restore": scrobble_fixes_module.restore,
    }
    if action not in handlers:
        return redirect(url_for("scrobble_fixes.page"))

    # The page posts these in the background (so it doesn't reload) and asks
    # for JSON; a plain form post still redirects back with a flash message.
    wants_json = request.headers.get("X-Requested-With") == "fetch"
    key = request.form.get("key", "")
    item = scrobble_fixes_module.get(key)
    if item is None:
        if wants_json:
            return jsonify({"ok": False, "message": "That song isn't on the list any more."}), 404
        return redirect(url_for("scrobble_fixes.page"))

    handlers[action](key)
    label = f"{item['artist']} - {item['name']}"
    message = {
        "mark-fixed": f"{label} marked as fixed.",
        "dismiss": f"{label} dismissed - it's left on the single.",
        "restore": f"{label} is back on the to-fix list.",
    }[action]
    if wants_json:
        fix_row = get_template_attribute("_scrobble_fix_row.html", "fix_row")
        updated = scrobble_fixes_module.view_item(key)
        return jsonify(
            {
                "ok": True,
                "message": message,
                "state": updated["state"],
                "html": str(fix_row(updated)),
                "counts": scrobble_fixes_module.counts(),
            }
        )
    flash(message)
    return redirect(url_for("scrobble_fixes.page"))
