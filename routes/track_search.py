"""Track Search."""

from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request

from spotify.spotify_client import get_authenticated_client
from web.login_check import credentials_configured

bp = Blueprint("track_search", __name__)


@bp.route("/search")
def page():
    if not credentials_configured():
        return render_template("search.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "search.html",
        needs_credentials=False,
        logged_in=sp is not None,
    )


@bp.route("/api/search")
def api_search():
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401

    query = request.args.get("q", "").strip()
    if not query:
        return jsonify([])

    results = sp.search(q=query, type="track", limit=10)
    tracks = []
    for track in results["tracks"]["items"]:
        images = track["album"].get("images") or []
        tracks.append(
            {
                "uri": track["uri"],
                "name": track["name"],
                "artists": ", ".join(a["name"] for a in track["artists"]),
                "first_artist": track["artists"][0]["name"] if track["artists"] else "",
                "image_url": images[0]["url"] if images else None,
            }
        )

    return jsonify(tracks)
