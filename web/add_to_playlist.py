"""Adding results to a playlist, for the tools that find songs."""

from __future__ import annotations

from flask import redirect, render_template, request, url_for
from spotipy import Spotify

from core.background_job import BackgroundJob
import playlists.playlist_filter as playlist_filter_module


def add_to_chosen_playlist(sp: Spotify, track_uris: list[str]) -> dict | None:
    """Adds songs to the playlist chosen in the form, making it first if it's
    a new one. Returns what the Done pages show, or None if none was chosen."""
    if request.form.get("destination_mode") == "new":
        name = request.form.get("destination_name", "").strip()
        if not name:
            return None
        playlist_id = playlist_filter_module.create_playlist(sp, name)
    else:
        playlist_id = request.form.get("destination_playlist_id")
        name = request.form.get("destination_playlist_name")
        if not playlist_id:
            return None
    added, skipped, local_skipped = playlist_filter_module.add_tracks_to_playlist(sp, playlist_id, track_uris)
    return {
        "added": added,
        "skipped": skipped,
        "local_skipped": local_skipped,
        "playlist_id": playlist_id,
        "playlist_name": name,
    }


def add_ticked_results(sp: Spotify, job: BackgroundJob, results_page: str, back: str):
    """Adds the ticked songs from job's results to the chosen playlist, and
    shows the Done page. Goes back to results_page if nothing was ticked or
    no playlist was chosen. back: where the Done page's button goes."""
    result_uris = {t["uri"] for t in job.result["results"]}
    ticked = [uri for uri in request.form.getlist("track") if uri in result_uris]
    done = add_to_chosen_playlist(sp, ticked) if ticked else None
    if done is None:
        return redirect(url_for(results_page))
    job.result = None
    return render_template("tracks_added.html", back_url=url_for(back), **done)
