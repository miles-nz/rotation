"""Who can use the app, and whether what it needs is set up."""

from __future__ import annotations

import functools
import os

from flask import jsonify, redirect, render_template, request, session, url_for

from spotify.spotify_client import get_authenticated_client


def credentials_configured() -> bool:
    return bool(
        os.environ.get("SPOTIFY_CLIENT_ID")
        and os.environ.get("SPOTIFY_CLIENT_SECRET")
        and os.environ.get("SPOTIFY_REDIRECT_URI")
    )


def owner_id() -> str | None:
    """The one Spotify account allowed to use the app."""
    return os.environ.get("SPOTIFY_OWNER_ID")


def owner_logged_in() -> bool:
    """Whether this browser logged in as that account."""
    return bool(owner_id()) and session.get("user_id") == owner_id()


# Everything else requires a browser that logged in as SPOTIFY_OWNER_ID.
# The Spotify token itself is shared server-side (the schedulers need it
# with no browser around), so this session check is what stops anyone who
# finds the URL from acting as the owner.
PUBLIC_ENDPOINTS = {"login.login", "login.callback", "login.logout", "static"}


def require_owner_session():
    if request.endpoint in PUBLIC_ENDPOINTS or not credentials_configured():
        return None
    if owner_logged_in():
        return None
    if request.method != "GET" or request.path.startswith("/api/"):
        return jsonify({"error": "not_authenticated"}), 401
    if request.endpoint != "home.page":
        return redirect(url_for("home.page"))
    return render_template("home.html", needs_credentials=False, logged_in=False, show_menu=False)


def lastfm_configured() -> bool:
    return bool(os.environ.get("LASTFM_API_KEY") and os.environ.get("LASTFM_USERNAME"))


def needs_spotify(*, lastfm: bool = False, back: str = "home.page"):
    """For routes that use Spotify: passes its client as the first argument,
    or sends you to log in if there isn't one. lastfm: whether Last.fm has to
    be set up too. back: the page to go to when something isn't set up."""

    def decorator(view):
        @functools.wraps(view)
        def wrapped(**kwargs):
            if not credentials_configured() or (lastfm and not lastfm_configured()):
                return redirect(url_for(back))
            sp = get_authenticated_client()
            if sp is None:
                return redirect(url_for("login.login"))
            return view(sp, **kwargs)

        return wrapped

    return decorator
