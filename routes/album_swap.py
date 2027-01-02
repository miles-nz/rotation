"""Album Swap.

Once a single already sitting on some playlists gets a full album release,
find every playlist track that's still the single version and swap it for
the matching album version, in the same position it occupied."""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

import lastfm.album_switches as album_switches_module
import lastfm.most_played as most_played_module
import lastfm.scrobble_fixes as scrobble_fixes_module
import playlists.kept_versions as kept_versions_module
import playlists.playlist_swap as playlist_swap_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import default_preferences
from web.jobs import HISTORY_NOTE, new_job, results_gone, start_job
from web.login_check import credentials_configured, lastfm_configured, needs_spotify

logger = logging.getLogger(__name__)

bp = Blueprint("album_swap", __name__)

_swap_job = new_job(
    "swap",
    [
        "playlists.playlist_swap",
        "lastfm.album_switches",
        "lastfm.scrobble_history",
        "playlists.playlist_cache",
        __name__,
    ]
)


def _run_album_swap_scan(album_id: str, playlist_ids: list[str]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return playlist_swap_module.find_swaps(
            sp, [album_id], playlist_ids, cancel_check=cancel_check
        )

    return target


def _run_album_switch_detect(window: str, playlist_ids: list[str]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        detected = album_switches_module.find_switched_albums(sp, window, cancel_check=cancel_check)
        if detected:
            result = playlist_swap_module.find_swaps(
                sp, [a["id"] for a in detected], playlist_ids, cancel_check=cancel_check
            )
        else:
            result = {"albums": [], "album": None, "swaps": []}

        # Detection works per edition (standard and deluxe can both be
        # detected); the scan folds editions into one family. Attach each
        # family's switched songs, and count the families with nothing to swap.
        families_with_swaps = {s["album_id"] for s in result["swaps"]}
        for album in result["albums"]:
            songs: dict[str, dict] = {}
            for entry in detected:
                if entry["id"] in album["edition_ids"]:
                    for song in entry["songs"]:
                        songs.setdefault(song["name"].lower(), song)
            album["songs"] = list(songs.values())
        return {
            **result,
            "detected": detected,
            "other_albums": sum(1 for a in result["albums"] if a["id"] not in families_with_swaps),
            "window_label": album_switches_module.WINDOW_LABELS[window],
        }

    return target


@bp.route("/album-swap")
def picker():
    if not credentials_configured():
        return render_template("album_swap.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "album_swap.html",
        needs_credentials=False,
        needs_lastfm=not lastfm_configured(),
        logged_in=sp is not None,
        default_prefs=default_preferences("album_swap", sp),
        detect_windows=album_switches_module.WINDOWS,
        default_detect_window=album_switches_module.DEFAULT_WINDOW,
        kept_versions=kept_versions_module.list_active() if sp is not None else [],
    )


@bp.route("/album-swap/unkeep", methods=["POST"])
@needs_spotify()
def unkeep(sp):
    uri = request.form.get("uri")
    if uri:
        kept_versions_module.unkeep(uri)
    return redirect(url_for("album_swap.picker"))


@bp.route("/api/search-albums")
def api_search_albums():
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401

    query = request.args.get("q", "").strip()
    if not query:
        return jsonify([])

    results = sp.search(q=query, type="album", limit=10)
    albums = []
    for album in results["albums"]["items"]:
        # Spotify's type=album search also returns singles/EPs - only full
        # albums are relevant here, since the whole point is finding the
        # album a single graduated into.
        if album.get("album_type") != "album":
            continue
        images = album.get("images") or []
        albums.append(
            {
                "id": album["id"],
                "name": album["name"],
                "artists": ", ".join(a["name"] for a in album.get("artists") or []),
                "image_url": images[0]["url"] if images else None,
            }
        )

    return jsonify(albums)


@bp.route("/api/recent-albums")
def api_recent_albums():
    if not lastfm_configured():
        return jsonify([])

    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401

    return jsonify(most_played_module.find_recent_released_albums(sp))


@bp.route("/api/album-tracks")
def api_album_tracks():
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401

    album_id = request.args.get("album_id", "").strip()
    if not album_id:
        return jsonify({"error": "missing_album_id"}), 400

    return jsonify(playlist_swap_module.get_album_tracks(sp, album_id))


@bp.route("/album-swap/scan")
@needs_spotify()
def scan(sp):
    album_id = request.args.get("album_id", "").strip()
    playlist_ids = request.args.getlist("playlist_id")
    if not album_id or not playlist_ids:
        return redirect(url_for("album_swap.picker"))

    return start_job(
        _swap_job,
        _run_album_swap_scan(album_id, playlist_ids),
        result_url=url_for("album_swap.scan_result"),
        back_url=url_for("album_swap.picker"),
        heading="Scanning playlists…",
        description="Reading your playlists to find single versions to swap for the album version. This can take a few minutes for large libraries.",
    )


@bp.route("/album-swap/detect")
@needs_spotify(lastfm=True, back="album_swap.picker")
def detect(sp):
    window = request.args.get("window", album_switches_module.DEFAULT_WINDOW)
    playlist_ids = request.args.getlist("playlist_id")
    if window not in album_switches_module.WINDOW_LABELS or not playlist_ids:
        return redirect(url_for("album_swap.picker"))

    return start_job(
        _swap_job,
        _run_album_switch_detect(window, playlist_ids),
        result_url=url_for("album_swap.scan_result"),
        back_url=url_for("album_swap.picker"),
        heading="Detecting switched albums…",
        description="Finding songs you've moved from the single to the album, then checking your playlists for the singles. " + HISTORY_NOTE,
    )


@bp.route("/album-swap/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _swap_job.result
    if result is None:
        return results_gone("album_swap.picker")

    return render_template(
        "album_swap_result.html",
        album=result["album"],
        albums=result["albums"],
        swaps=result["swaps"],
        detected=result.get("detected"),
        other_albums=result.get("other_albums", 0),
        window_label=result.get("window_label"),
    )


@bp.route("/album-swap/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    result = _swap_job.result
    if result is None:
        return results_gone("album_swap.picker")

    swaps_by_id = {s["id"]: s for s in result["swaps"]}
    kept = {
        swaps_by_id[sid]["single"]["uri"]: swaps_by_id[sid]
        for sid in request.form.getlist("keep_id")
        if sid in swaps_by_id
    }
    # Keeping a track covers every row for it, even one still ticked to swap.
    selected = [
        swaps_by_id[sid]
        for sid in request.form.getlist("swap_id")
        if sid in swaps_by_id and swaps_by_id[sid]["single"]["uri"] not in kept
    ]
    if not selected and not kept:
        return redirect(url_for("album_swap.scan_result"))

    for swap in kept.values():
        kept_versions_module.keep(swap)

    summary = playlist_swap_module.apply_swaps(sp, selected)
    _swap_job.result = None

    # The swapped songs' scrobbles are probably still filed under the
    # single on Last.fm - put them on the Scrobble Fixes list. The swap
    # itself has already happened, so a failure here shouldn't hide that.
    fixes_added = 0
    if lastfm_configured():
        try:
            fixes_added = scrobble_fixes_module.add_from_swaps(selected)
        except Exception:
            logger.warning("couldn't add swapped songs to Scrobble Fixes", exc_info=True)

    return render_template(
        "album_swap_done.html",
        summary=[{"id": pid, **entry} for pid, entry in summary.items()],
        fixes_added=fixes_added,
        kept_count=len(kept),
    )
