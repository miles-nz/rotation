"""All Playlists, and the list of playlists that every playlist picker uses."""

from __future__ import annotations

from flask import Blueprint, jsonify, render_template

from spotify.spotify_client import get_authenticated_client
from web.login_check import credentials_configured

bp = Blueprint("all_playlists", __name__)


@bp.route("/api/playlists")
def api_playlists():
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401

    playlists = []
    results = sp.current_user_playlists(limit=50)
    while results:
        for playlist in results["items"]:
            images = playlist.get("images") or []
            playlists.append(
                {
                    "id": playlist["id"],
                    "name": playlist["name"],
                    "image_url": images[0]["url"] if images else None,
                }
            )
        results = sp.next(results) if results.get("next") else None

    return jsonify(playlists)


@bp.route("/all-playlists")
def page():
    if not credentials_configured():
        return render_template("all_playlists.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "all_playlists.html",
        needs_credentials=False,
        logged_in=sp is not None,
    )
