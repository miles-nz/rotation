"""Song Facts."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

import playlists.song_facts as song_facts_module
from web.login_check import credentials_configured

bp = Blueprint("song_facts", __name__)


def _song_facts_page(error: str | None = None, **typed):
    """typed: what was in the form that had an error, to put back in it."""
    return render_template(
        "song_facts.html",
        needs_credentials=not credentials_configured(),
        songs=song_facts_module.list_songs(),
        max_length=song_facts_module.MAX_FACT_LENGTH,
        error=error,
        typed=typed,
    )


@bp.route("/song-facts")
def page():
    return _song_facts_page()


@bp.route("/song-facts/add", methods=["POST"])
def add():
    """Facts for one song, or for several pasted in together."""
    form = request.form
    try:
        if "pasted" in form:
            entries = song_facts_module.parse(form["pasted"])
        else:
            entries = [(form.get("title", ""), form.get("artist", ""), form.get("facts", "").splitlines())]
        added = song_facts_module.add(entries)
    except ValueError as e:
        return _song_facts_page(str(e), **form.to_dict()), 400
    flash(f"Added {added} fact{'' if added == 1 else 's'}." if added else "You already had all of those.")
    return redirect(url_for("song_facts.page"))


@bp.route("/song-facts/edit", methods=["POST"])
def edit():
    form = request.form
    title, artist = form.get("title", ""), form.get("artist", "")
    facts = [] if form.get("action") == "delete" else form.get("facts", "").splitlines()
    try:
        song_facts_module.replace(title, artist, facts)
    except ValueError as e:
        return _song_facts_page(str(e), editing=(title, artist), edited=form.get("facts", "")), 400
    flash(f"Saved {title}." if any(f.strip() for f in facts) else f"Deleted the facts for {title}.")
    return redirect(url_for("song_facts.page"))
