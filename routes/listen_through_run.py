"""Listen Through: the listen-through itself, once it's started."""

from __future__ import annotations

from flask import Blueprint, flash, jsonify, redirect, request, session, url_for
from spotipy import SpotifyException

import listen_through.listing as listen_listing_module
import listen_through.run as listen_run_module
import listen_through.songs as listen_songs_module
import listen_through.store as listen_store_module
import playlists.playlist_cache as playlist_cache_module
from spotify.spotify_client import get_authenticated_client
from web.listen_through import SPOTIFY_TRACK_ID, listen_ready, start_listen_job

bp = Blueprint("listen_through_run", __name__)


@bp.route("/listen-through/run/add", methods=["POST"])
def add_song():
    back = redirect(url_for("listen_through.page") + "#add-song")
    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login.login"))
    match = SPOTIFY_TRACK_ID.search(request.form.get("link", "").strip())
    if match is None:
        flash("Search for a song, or paste a Spotify song link.")
        return back
    try:
        raw = sp.track(match.group(1) or match.group(2))
    except SpotifyException:
        flash("Spotify couldn't find that song.")
        return back
    track = listen_songs_module.compact(playlist_cache_module.track_dict(raw, None))
    label = f"{track['name']} by {track['artists']}"
    try:
        result = listen_run_module.add_song(track)
    except listen_run_module.AlreadyIn as already:
        flash(f"{label} is already in the listen-through{' - you heard it' if already.heard else ''}.")
        return back
    if result is None:
        return redirect(url_for("listen_through.page"))
    listen_store_module.add_song(track)  # so changing the song list later keeps it
    ahead = result["ahead"]
    if ahead < listen_run_module.UP_NEXT_SIZE:
        # Into up next now, rather than at the next hourly update.
        listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True), min_age_seconds=0)
        flash(f"Added {label}, {ahead:,} song{'s' if ahead != 1 else ''} from where you are - it's going into up next.")
    else:
        flash(f"Added {label}, {ahead:,} songs from where you are.")
    return back


@bp.route("/api/listen-through/updating")
def api_updating():
    return jsonify({"updating": listen_run_module.is_updating()})


@bp.route("/listen-through/start", methods=["POST"])
def start():
    ready = listen_ready()
    if not ready or listen_run_module.load() is not None or get_authenticated_client() is None:
        return redirect(url_for("listen_through.page"))
    if "confirm" not in request.form:
        flash("Tick the box to confirm the song list is final, then start.")
        return redirect(url_for("listen_through.page") + "#start")
    current = listen_listing_module.current(*ready)
    songs, chains = current["view"]["songs"], current["chains"]

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        run = listen_run_module.start(sp, songs, chains)
        return {"message": (
            f"Started: {len(run['songs']):,} songs shuffled, and the first ones are in your "
            f"\"{run['playlist_name']}\" playlist."
        )}

    return start_listen_job(
        target,
        "Starting your listen-through…",
        "Shuffling the song list with each artist's songs spread apart, then making the up next playlist.",
    )


@bp.route("/listen-through/apply", methods=["POST"])
def apply():
    """Applies the changed song list to the listen-through under way: what's
    been heard or skipped stays, everything still to come is reshuffled
    from the list as it is now."""
    ready = listen_ready()
    if not ready or listen_run_module.load() is None:
        return redirect(url_for("listen_through.page"))
    if "confirm" not in request.form:
        flash("Tick the box to confirm, then apply the changes.")
        return redirect(url_for("listen_through.page") + "#start")
    current = listen_listing_module.current(*ready)
    result = listen_run_module.rebuild(current["view"]["songs"], current["chains"])
    session.pop("listen_setup", None)
    if result is None:
        return redirect(url_for("listen_through.page"))
    listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True), min_age_seconds=0)
    flash(
        f"Changes applied. Your {result['heard']:,} heard and {result['skipped']:,} skipped songs are kept; "
        f"the {result['to_come']:,} songs still to come are reshuffled ({result['new']:,} new, "
        f"{result['gone']:,} taken out). Up next is being updated."
    )
    return redirect(url_for("listen_through.page"))


@bp.route("/listen-through/put-back", methods=["POST"])
def put_back():
    uris = request.form.getlist("uri")
    if uris:
        listen_run_module.put_back(uris)
        # Straight into up next, rather than at the next hourly update.
        listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True), min_age_seconds=0)
        flash(f"Put back {len(uris)} song{'s' if len(uris) != 1 else ''}. They're at the front of up next.")
    return redirect(request.form.get("next") or url_for("listen_through_views.skipped"))


@bp.route("/listen-through/mark-played", methods=["POST"])
def mark_played():
    uris = request.form.getlist("uri")
    if uris:
        count = listen_run_module.mark_played(uris)
        flash(f"Marked {count} song{'s' if count != 1 else ''} as played.")
    return redirect(request.form.get("next") or url_for("listen_through_views.skipped"))


@bp.route("/listen-through/end", methods=["POST"])
def end():
    if request.form.get("confirm", "").strip().lower() != "end":
        flash("Type END to confirm.")
        return redirect(url_for("listen_through.page") + "#end")
    listen_run_module.end()
    flash("Ended the listen-through. The up next playlist was left as it is.")
    return redirect(url_for("listen_through.page"))
