"""Removal History.

Every removal Duplicate Finder / Playlist Cleanup (standalone or in a
Cascade) makes is logged, so tracks can be put back later - usually a
missing song is only noticed days afterwards in Spotify itself."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import playlists.removal_history as removal_history_module
from web.login_check import needs_spotify

bp = Blueprint("removal_history", __name__)


@bp.route("/removal-history")
@needs_spotify()
def page(sp):
    return render_template(
        "removal_history.html",
        entries=removal_history_module.load_history(),
        max_entries=removal_history_module.MAX_ENTRIES,
    )


@bp.route("/removal-history/<entry_id>/restore", methods=["POST"])
@needs_spotify()
def restore(sp, entry_id: str):
    # "all" is the done screen's Undo shortcut; otherwise only the ticked
    # tracks from the history page.
    keys = None if request.form.get("all") else set(request.form.getlist("track"))
    if keys is not None and not keys:
        return redirect(url_for("removal_history.page"))

    summary = removal_history_module.restore(sp, entry_id, keys)
    return render_template("removal_history_restored.html", summary=summary)
