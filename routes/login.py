"""Logging in with Spotify, and out."""

from __future__ import annotations

import logging
import secrets

from flask import Blueprint, redirect, render_template, request, session, url_for
from spotipy.cache_handler import MemoryCacheHandler

from spotify.spotify_client import client_for_token, make_oauth, save_token
from web.login_check import owner_id

logger = logging.getLogger(__name__)

bp = Blueprint("login", __name__)


@bp.route("/login")
def login():
    # Random state, checked in /callback, so a login can only be completed
    # by the browser that started it.
    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state
    return redirect(make_oauth(open_browser=False).get_authorize_url(state=state))


@bp.route("/callback")
def callback():
    expected_state = session.pop("oauth_state", None)
    # As bytes, since compare_digest only takes ASCII strings.
    state = request.args.get("state", "").encode()
    if not expected_state or not secrets.compare_digest(state, expected_state.encode()):
        return render_template(
            "login_error.html",
            message="That login link expired or came from a different browser. "
            "Make sure you open the app at the same address as SPOTIFY_REDIRECT_URI.",
        ), 400
    code = request.args.get("code")
    if not code:
        return redirect(url_for("home.page"))

    # Exchange the code in memory first - only the owner's token is ever
    # written to the shared token file the rest of the app uses.
    cache = MemoryCacheHandler()
    access_token = make_oauth(open_browser=False, cache_handler=cache).get_access_token(
        code, as_dict=False, check_cache=False
    )
    user_id = client_for_token(access_token).current_user()["id"]

    if not owner_id():
        return render_template(
            "login_error.html",
            message="This app only lets its owner in, but SPOTIFY_OWNER_ID isn't set.",
            user_id=user_id,
        ), 403
    if user_id != owner_id():
        logger.warning("Rejected Spotify login from non-owner account %s", user_id)
        return render_template("login_error.html", message="This app is private."), 403

    save_token(cache.get_cached_token())
    session.clear()
    session["user_id"] = user_id
    session.permanent = True
    return redirect(url_for("home.page"))


@bp.route("/logout")
def logout():
    # Only forgets this browser - the shared token stays so the daily
    # scans and snapshots keep running.
    session.clear()
    return redirect(url_for("home.page"))
