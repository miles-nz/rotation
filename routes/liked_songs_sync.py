"""Liked Songs Sync."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

from core.sync import apply_diff, get_target_diff
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, needs_spotify
from web.track_labels import NAME_LOOKUP_THRESHOLD, track_labels

bp = Blueprint("liked_songs_sync", __name__)

_sync_job = new_job("sync", ["core.sync", __name__])


def _run_sync_diff(playlist_id_1: str, playlist_id_2: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return get_target_diff(sp, playlist_id_1, playlist_id_2, cancel_check=cancel_check)

    return target


@bp.route("/liked-songs-sync")
def picker():
    if not credentials_configured():
        return render_template("liked_songs_sync.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "liked_songs_sync.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=default_preferences("liked_songs_sync", sp),
    )


@bp.route("/liked-songs-sync/diff")
@needs_spotify()
def diff(sp):
    playlist_id_1 = request.args.get("playlist_id_1")
    playlist_id_2 = request.args.get("playlist_id_2")
    if not playlist_id_1 or not playlist_id_2:
        return redirect(url_for("liked_songs_sync.picker"))

    return start_job(
        _sync_job,
        _run_sync_diff(playlist_id_1, playlist_id_2),
        result_url=url_for("liked_songs_sync.diff_result"),
        back_url=url_for("liked_songs_sync.picker"),
        heading="Refreshing…",
        description="Reading your playlists and Liked Songs. This can take a few minutes for large libraries.",
    )


@bp.route("/liked-songs-sync/diff/result")
@needs_spotify()
def diff_result(sp):
    if _sync_job.result is None:
        return results_gone("liked_songs_sync.picker")
    to_add, to_remove = _sync_job.result

    if len(to_add) + len(to_remove) > NAME_LOOKUP_THRESHOLD:
        return render_template(
            "diff.html",
            add_count=len(to_add),
            remove_count=len(to_remove),
            names_loaded=False,
        )

    return render_template(
        "diff.html",
        add_count=len(to_add),
        remove_count=len(to_remove),
        add_labels=track_labels(sp, to_add),
        remove_labels=track_labels(sp, to_remove),
        names_loaded=True,
    )


@bp.route("/liked-songs-sync/diff/names")
@needs_spotify()
def diff_names(sp):
    if _sync_job.result is None:
        return results_gone("liked_songs_sync.picker")
    to_add, to_remove = _sync_job.result

    return render_template(
        "diff.html",
        add_count=len(to_add),
        remove_count=len(to_remove),
        add_labels=track_labels(sp, to_add),
        remove_labels=track_labels(sp, to_remove),
        names_loaded=True,
    )


@bp.route("/liked-songs-sync/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    if _sync_job.result is None:
        return results_gone("liked_songs_sync.picker")
    to_add, to_remove = _sync_job.result
    apply_diff(sp, to_add, to_remove)
    _sync_job.result = None

    return render_template("result.html", added=len(to_add), removed=len(to_remove))
