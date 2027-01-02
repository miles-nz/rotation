"""Most Played.

Your most-scrobbled tracks, artists, or albums from Last.fm, enriched with
Spotify metadata (release date, genre, popularity) for filtering. Artists
and Albums mode are read-only browsing; only Tracks mode can add results
to a playlist."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import lastfm.lastfm_client as lastfm_client_module
import lastfm.most_played as most_played_module
from spotify.spotify_client import get_authenticated_client
from web.add_to_playlist import add_ticked_results
from web.jobs import HISTORY_NOTE, new_job, results_gone, start_job
from web.login_check import credentials_configured, lastfm_configured, needs_spotify

bp = Blueprint("most_played", __name__)

_most_played_job = new_job("most-played", ["lastfm.most_played", "lastfm.scrobble_history", __name__])


def _run_most_played_scan(entity_type: str, period: str, count: int, criteria: list[dict]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = most_played_module.find_most_played(
            sp, entity_type, period, count, criteria, cancel_check=cancel_check
        )
        return {"entity_type": entity_type, "count": count, **result}

    return target


@bp.route("/most-played")
def picker():
    if not credentials_configured():
        return render_template("most_played.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "most_played.html",
        needs_credentials=False,
        needs_lastfm=not lastfm_configured(),
        logged_in=sp is not None,
        field_operators=most_played_module.FIELD_OPERATORS,
        periods=lastfm_client_module.PERIODS,
    )


@bp.route("/most-played/scan")
@needs_spotify(lastfm=True)
def scan(sp):
    entity_type = request.args.get("entity_type")
    period = request.args.get("period", "overall")
    count = request.args.get("count", type=int)
    fields = request.args.getlist("field")
    operators = request.args.getlist("operator")
    values = request.args.getlist("value")
    value2s = request.args.getlist("value2")

    if (
        entity_type not in most_played_module.FIELD_OPERATORS
        or period not in lastfm_client_module.PERIODS
        or not count
        or len(fields) != len(operators)
        or len(fields) != len(values)
        or len(fields) != len(value2s)
        or any(not v for v in values)
    ):
        return redirect(url_for("most_played.picker"))

    count = max(1, min(count, 200))
    criteria = [
        {"field": f, "operator": o, "value": v, "value2": v2 or None}
        for f, o, v, v2 in zip(fields, operators, values, value2s)
    ]

    return start_job(
        _most_played_job,
        _run_most_played_scan(entity_type, period, count, criteria),
        result_url=url_for("most_played.scan_result"),
        back_url=url_for("most_played.picker"),
        heading="Looking up your most played…",
        description="Reading Last.fm and matching songs on Spotify. With First Played or Last Played conditions: " + HISTORY_NOTE[0].lower() + HISTORY_NOTE[1:],
    )


@bp.route("/most-played/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _most_played_job.result
    if result is None:
        return results_gone("most_played.picker")

    return render_template(
        "most_played_result.html",
        entity_type=result["entity_type"],
        results=result["results"],
        unresolved_count=result["unresolved_count"],
        count=result["count"],
        scanned_count=result["scanned_count"],
        truncated=result["truncated"],
    )


@bp.route("/most-played/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    result = _most_played_job.result
    if result is None:
        return results_gone("most_played.picker")
    if result["entity_type"] != "track":
        return redirect(url_for("most_played.picker"))

    return add_ticked_results(sp, _most_played_job, "most_played.scan_result", back="most_played.picker")
