"""Pages shown instead when something goes wrong."""

from __future__ import annotations

from flask import jsonify, render_template, request


def spotify_rate_limited(exc):
    """A page load hit a Spotify rate limit too long to wait out (jobs show
    the same message on their progress page instead)."""
    message = str(exc)
    if request.method != "GET" or request.path.startswith("/api/"):
        return jsonify({"error": message}), 429
    return render_template("spotify_rate_limited.html", message=message), 429
