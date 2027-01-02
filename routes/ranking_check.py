"""Ranking Check.

Finds songs whose ranking playlist (best to worst, e.g. "one" to "four")
doesn't match the yearly playlist's order or how much they're played.
A move between ranking playlists is a button per song, and the page comes
back to the results afterwards so several can be worked through in one
go; reordering the yearly playlist is left to the user. Manual only, not
a Cascade step."""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

import core.local_year as local_year
import playlists.ranking_check as ranking_check_module
import playlists.ranking_dismissals as ranking_dismissals_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import HISTORY_NOTE, new_job, results_gone, start_job
from web.login_check import credentials_configured, lastfm_configured, needs_spotify

logger = logging.getLogger(__name__)

bp = Blueprint("ranking_check", __name__)

_ranking_job = new_job(
    "ranking",
    [
        "playlists.ranking_check",
        "playlists.playlist_cache",
        "lastfm.scrobble_history",
        __name__,
    ]
)


def _run_ranking_check_scan(tier_ids: list[str], year_id: str, period: str, only_added: bool):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = ranking_check_module.find_inconsistencies(
            sp,
            [{"id": tier_id} for tier_id in tier_ids],
            year_id,
            period,
            only_added,
            ranking_dismissals_module.active(),
            cancel_check=cancel_check,
        )
        ranking_dismissals_module.restore(result["stale_dismissals"])
        return result

    return target


@bp.route("/ranking-check")
def picker():
    if not credentials_configured():
        return render_template("ranking_check.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "ranking_check.html",
        needs_credentials=False,
        needs_lastfm=not lastfm_configured(),
        logged_in=sp is not None,
        default_prefs=default_preferences("ranking_check", sp),
        periods=ranking_check_module.PERIODS,
        default_period=ranking_check_module.DEFAULT_PERIOD,
        dismissals=ranking_dismissals_module.list_active() if sp is not None else [],
        current_year=local_year.current_year(),
    )


@bp.route("/ranking-check/scan")
@needs_spotify(lastfm=True)
def scan(sp):
    tier_ids = request.args.getlist("tier_id")
    year_id = request.args.get("year_id")
    period = request.args.get("period", ranking_check_module.DEFAULT_PERIOD)
    if len(tier_ids) < 2 or not all(tier_ids) or not year_id:
        return redirect(url_for("ranking_check.picker"))

    return start_job(
        _ranking_job,
        _run_ranking_check_scan(tier_ids, year_id, period, request.args.get("only_added") == "1"),
        result_url=url_for("ranking_check.scan_result"),
        back_url=url_for("ranking_check.picker"),
        heading="Checking your rankings…",
        description="Reading Last.fm and comparing your ranking playlists. " + HISTORY_NOTE,
    )


@bp.route("/ranking-check/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _ranking_job.result
    if result is None:
        return results_gone("ranking_check.picker")

    played_more = request.args.get("played_more") == "1"
    shown = ranking_check_module.view(result["results"], played_more)
    return render_template(
        "ranking_check_result.html",
        unranked_days=ranking_check_module.UNRANKED_TAIL_DAYS,
        demotion_min_days=ranking_check_module.DEMOTION_MIN_DAYS,
        **{
            **result,
            "results": shown["results"],
            "total_flagged": shown["total"],
            "played_more": played_more,
            "all_total": len(result["results"]),
            "played_more_total": ranking_check_module.view(result["results"], True)["total"],
        },
    )


def _ranking_check_entry(key: str | None):
    """The result entry for key from the last scan, or None."""
    result = _ranking_job.result
    if result is None or not key:
        return None
    return next((r for r in result["results"] if r["key"] == key), None)


def _ranking_check_back(entry: dict | None):
    """Back to the results, in the view the form was posted from, at the
    song's card."""
    played_more = request.form.get("played_more") == "1"
    url = url_for("ranking_check.scan_result", played_more=1) if played_more else url_for("ranking_check.scan_result")
    if entry is not None:
        url += "#song-" + entry["key"].replace(":", "-")
    return redirect(url)


def _ranking_check_by_fetch() -> bool:
    """The results page sends moves and undos with fetch and updates the card
    in place, so it asks for JSON; a plain form post (no JavaScript) still gets
    sent back to the results."""
    return request.accept_mimetypes.best_match(["application/json", "text/html"]) == "application/json"


def _ranking_check_answer(entry: dict | None, error: str | None = None, code: int = 200):
    if not _ranking_check_by_fetch():
        return _ranking_check_back(entry)
    if error and _ranking_job.result is None:
        error = "Those results have gone, so nothing was changed. Run the check again."
    return jsonify({"ok": False, "error": error} if error else {"ok": True, "status": entry["status"]}), code


@bp.route("/ranking-check/move", methods=["POST"])
@needs_spotify()
def move(sp):
    entry = _ranking_check_entry(request.form.get("key"))
    tier = request.form.get("tier", type=int)
    move = next((m for m in entry["moves"] if m["tier"] == tier), None) if entry else None
    if entry is None or entry["status"] is not None or move is None:
        return _ranking_check_answer(entry, "That song can't be moved from here - reload the results.", 409)

    tiers = _ranking_job.result["tiers"]
    try:
        history_id = ranking_check_module.move_song(sp, entry, tiers, tier)
    except Exception:
        if not _ranking_check_by_fetch():
            raise
        logger.exception("ranking check: moving '%s' failed", entry["name"])
        return _ranking_check_answer(entry, "Spotify didn't accept the move - try again.", 502)
    verb = move["label"].split(" ", 1)[0]
    done = {"Add": "Added to", "Keep": "Now only in", "Move": "Moved to"}[verb]
    entry["status"] = {"kind": "moved", "text": f"{done} {tiers[tier]['name']}", "tier": tier, "history_id": history_id}
    return _ranking_check_answer(entry)


@bp.route("/ranking-check/undo", methods=["POST"])
@needs_spotify()
def undo(sp):
    entry = _ranking_check_entry(request.form.get("key"))
    moved = entry["status"] if entry else None
    if moved is None or moved["kind"] != "moved":
        return _ranking_check_answer(entry, "That move can't be undone from here - reload the results.", 409)

    try:
        ranking_check_module.undo_move(sp, entry, _ranking_job.result["tiers"], moved["tier"], moved["history_id"])
    except Exception:
        if not _ranking_check_by_fetch():
            raise
        logger.exception("ranking check: undoing the move of '%s' failed", entry["name"])
        return _ranking_check_answer(entry, "Spotify didn't accept it - try again.", 502)
    entry["status"] = None
    return _ranking_check_answer(entry)


@bp.route("/ranking-check/dismiss", methods=["POST"])
@needs_spotify()
def dismiss(sp):
    entry = _ranking_check_entry(request.form.get("key"))
    if entry is None or entry["status"] is not None:
        return _ranking_check_back(entry)

    until = ranking_dismissals_module.dismiss(entry)
    entry["status"] = {"kind": "dismissed", "until": until}
    return _ranking_check_back(entry)


@bp.route("/ranking-check/restore", methods=["POST"])
@needs_spotify()
def restore(sp):
    key = request.form.get("key")
    if key:
        ranking_dismissals_module.restore([key])

    # Undo from the results page goes back there; a restore from the
    # dismissed list on the picker stays on the picker.
    entry = _ranking_check_entry(key)
    if request.form.get("from") == "result" and entry is not None:
        if entry["status"] and entry["status"]["kind"] == "dismissed":
            entry["status"] = None
        return _ranking_check_back(entry)
    return redirect(url_for("ranking_check.picker"))
