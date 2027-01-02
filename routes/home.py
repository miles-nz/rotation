"""The homepage, menu and notifications."""

from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

import core.cascade_scheduler as cascade_scheduler
import lastfm.album_switches as album_switches_module
import listen_through.run as listen_run_module
import playlists.song_details as song_details_module
from spotify.spotify_client import get_authenticated_client
from web.appearance import full_screen_settings
from web.defaults import default_cascade_steps, default_preferences
from web.login_check import credentials_configured, lastfm_configured
from web.navigation import current_notifications
from web.times import ago

bp = Blueprint("home", __name__)

# Short names for cascade step types, for the homepage's one-line summary
# of the default Cascade (cascade.html's STEP_DEFS has the full names).
_CASCADE_STEP_LABELS = {
    "duplicates": "Duplicates",
    "playlist_filter": "Filter",
    "playlist_cleanup": "Cleanup",
    "playlist_diff": "Diff",
    "sync": "Sync",
}


@bp.route("/health")
def health():
    return "ok", 200


@bp.route("/")
def page():
    if not credentials_configured():
        return render_template("home.html", needs_credentials=True, show_menu=False)

    logged_in = get_authenticated_client() is not None
    return render_template(
        "home.html",
        needs_credentials=False,
        logged_in=logged_in,
        show_menu=logged_in,
        full_screen=full_screen_settings(),
        lastfm_ready=lastfm_configured(),
        play_periods=song_details_module.PLAY_PERIODS,
    )


@bp.route("/menu")
def menu():
    """Every tool. Opened over the current page by static/menu.js, which asks
    for just the contents (?panel=1); a page of its own without JavaScript."""
    if not credentials_configured():
        return redirect(url_for("home.page"))
    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("home.page"))
    # The same steps /cascade/start-default would run, so the menu only
    # offers Start when there's something runnable.
    runnable = cascade_scheduler.canonicalize_default_cascade(default_cascade_steps(sp) or [])
    listen_run = listen_run_module.load()
    return render_template(
        "_menu.html" if request.args.get("panel") == "1" else "menu.html",
        listen_run={"total": len(listen_run["songs"]), "started_ago": ago(listen_run["started_at"])} if listen_run else None,
        cascade_step_labels=[_CASCADE_STEP_LABELS.get(step["type"], step["type"]) for step in runnable],
        prepend_default=default_preferences("playlist_prepend", sp),
        album_swap_default=default_preferences("album_swap", sp),
        album_swap_can_detect=lastfm_configured(),
        album_swap_window=album_switches_module.DEFAULT_WINDOW,
        album_swap_window_label=album_switches_module.WINDOW_LABELS[album_switches_module.DEFAULT_WINDOW],
    )


@bp.route("/notifications")
def notifications():
    """What needs doing. Opened over the current page by static/menu.js, like
    the menu; a page of its own without JavaScript."""
    if not credentials_configured() or get_authenticated_client() is None:
        return redirect(url_for("home.page"))
    return render_template(
        "_notifications.html" if request.args.get("panel") == "1" else "notifications.html",
        notifications=current_notifications(),
        ago=ago,
    )


@bp.route("/api/notifications/count")
def notifications_count():
    return jsonify({"count": len(current_notifications())})
