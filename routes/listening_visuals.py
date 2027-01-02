"""Listening Visuals.

Read-only, artistic views of Last.fm listening history, drawn from the
local scrobble store. One page with a switcher between visualisations.
The chosen visualisation and range are remembered in the browser, and
days/times are worked out there too (in its local time zone - the server
runs in UTC), so the bare page just hands off to the browser, which
redirects to the last-used visualisation's prepare route with UTC
timestamps. Manual only, not a Cascade step."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

from spotify.spotify_client import get_authenticated_client
import visuals.artist_river as artist_river_module
import visuals.listening_shape as listening_shape_module
from web.jobs import HISTORY_NOTE, new_job, start_job
from web.login_check import credentials_configured, lastfm_configured, needs_spotify

bp = Blueprint("listening_visuals", __name__)

_visuals_job = new_job(
    "visuals",
    [
        "lastfm.scrobble_history",
        "lastfm.most_played",
        "visuals.album_colours",
        "visuals.artist_river",
        "visuals.listening_shape",
        __name__,
    ]
)


def _run_listening_shape(from_ts: int, to_ts: int, settings: dict):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = listening_shape_module.build(sp, from_ts, to_ts, cancel_check=cancel_check)
        return {"view": "shape", "from_ts": from_ts, "to_ts": to_ts, "settings": settings, **result}

    return target


def _run_colour_month(from_ts: int, to_ts: int, settings: dict):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        # The same plays-with-album-colours Listening Shape draws - the
        # month's tiles are worked out in the browser.
        result = listening_shape_module.build(sp, from_ts, to_ts, cancel_check=cancel_check)
        return {"view": "month", "from_ts": from_ts, "to_ts": to_ts, "settings": settings, **result}

    return target


def _run_artist_river(from_ts: int, to_ts: int, settings: dict):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = artist_river_module.build(sp, from_ts, to_ts, cancel_check=cancel_check)
        return {"view": "river", "from_ts": from_ts, "to_ts": to_ts, "settings": settings, **result}

    return target


LISTENING_VISUALS = [
    {
        "key": "shape",
        "label": "Listening Shape",
        "prepare_endpoint": "listening_visuals.listening_shape_prepare",
        "default_range": "30",
    },
    {
        "key": "river",
        "label": "Artist river",
        "prepare_endpoint": "listening_visuals.artist_river_prepare",
        "default_range": "12m",
    },
    {
        "key": "month",
        "label": "Colour of your month",
        "prepare_endpoint": "listening_visuals.colour_month_prepare",
        "default_range": "month",
    },
]


def _listening_visuals_template(**context):
    visuals = [
        {
            "key": v["key"],
            "label": v["label"],
            "prepare_url": url_for(v["prepare_endpoint"]),
            "default_range": v["default_range"],
        }
        for v in LISTENING_VISUALS
    ]
    return render_template("listening_visuals.html", visuals=visuals, **context)


@bp.route("/listening-visuals")
def page():
    if not credentials_configured():
        return _listening_visuals_template(needs_credentials=True, view=None)

    sp = get_authenticated_client()
    return _listening_visuals_template(
        needs_credentials=False,
        needs_lastfm=not lastfm_configured(),
        logged_in=sp is not None,
        view=None,
    )


def _visual_settings(default_range: str) -> dict:
    """The range a prepare route was asked for, as the browser described
    it - handed back to the page so its controls show what's displayed."""
    return {
        "range": request.args.get("range", default_range),
        "start": request.args.get("start", ""),
        "end": request.args.get("end", ""),
        "month": request.args.get("month", ""),
    }


@bp.route("/listening-visuals/shape/prepare")
@needs_spotify(lastfm=True, back="listening_visuals.page")
def listening_shape_prepare(sp):
    from_ts = request.args.get("from_ts", type=int)
    to_ts = request.args.get("to_ts", type=int)
    # A day of slack for daylight saving changes, since the browser picks
    # the range in local days.
    max_span = (listening_shape_module.MAX_DAYS + 1) * 24 * 60 * 60
    if from_ts is None or to_ts is None or not 0 < to_ts - from_ts <= max_span:
        return redirect(url_for("listening_visuals.page"))
    return start_job(
        _visuals_job,
        _run_listening_shape(from_ts, to_ts, _visual_settings("30")),
        result_url=url_for("listening_visuals.listening_shape"),
        back_url=url_for("home.page"),
        heading="Loading Listening Shape…",
        description="Reading Last.fm and album art colours. " + HISTORY_NOTE,
    )


@bp.route("/listening-visuals/river/prepare")
@needs_spotify(lastfm=True, back="listening_visuals.page")
def artist_river_prepare(sp):
    # No maximum span - the river can show all time (from_ts 0), which is
    # bucketed by month in the browser past two years.
    from_ts = request.args.get("from_ts", type=int)
    to_ts = request.args.get("to_ts", type=int)
    if from_ts is None or to_ts is None or from_ts < 0 or to_ts <= from_ts:
        return redirect(url_for("listening_visuals.page"))

    return start_job(
        _visuals_job,
        _run_artist_river(from_ts, to_ts, _visual_settings("12m")),
        result_url=url_for("listening_visuals.artist_river"),
        back_url=url_for("home.page"),
        heading="Loading Artist river…",
        description="Reading Last.fm. " + HISTORY_NOTE,
    )


@bp.route("/listening-visuals/river")
def artist_river():
    result = _visuals_job.result
    if not credentials_configured() or result is None or result.get("view") != "river":
        return redirect(url_for("listening_visuals.page"))

    return _listening_visuals_template(
        needs_credentials=False,
        needs_lastfm=False,
        logged_in=True,
        view="river",
        river=result,
    )


@bp.route("/listening-visuals/month/prepare")
@needs_spotify(lastfm=True, back="listening_visuals.page")
def colour_month_prepare(sp):
    from_ts = request.args.get("from_ts", type=int)
    to_ts = request.args.get("to_ts", type=int)
    # One calendar month, plus a day of slack for daylight saving changes.
    if from_ts is None or to_ts is None or not 0 < to_ts - from_ts <= 32 * 24 * 60 * 60:
        return redirect(url_for("listening_visuals.page"))

    return start_job(
        _visuals_job,
        _run_colour_month(from_ts, to_ts, _visual_settings("month")),
        result_url=url_for("listening_visuals.colour_month"),
        back_url=url_for("home.page"),
        heading="Loading Colour of your month…",
        description="Reading Last.fm and album art colours. " + HISTORY_NOTE,
    )


@bp.route("/listening-visuals/month")
def colour_month():
    result = _visuals_job.result
    if not credentials_configured() or result is None or result.get("view") != "month":
        return redirect(url_for("listening_visuals.page"))

    return _listening_visuals_template(
        needs_credentials=False,
        needs_lastfm=False,
        logged_in=True,
        view="month",
        month=result,
    )


@bp.route("/listening-visuals/shape")
def listening_shape():
    result = _visuals_job.result
    if not credentials_configured() or result is None or result.get("view") != "shape":
        return redirect(url_for("listening_visuals.page"))

    return _listening_visuals_template(
        needs_credentials=False,
        needs_lastfm=False,
        logged_in=True,
        view="shape",
        shape=result,
        max_days=listening_shape_module.MAX_DAYS,
    )
