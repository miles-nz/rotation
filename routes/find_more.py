"""Find More Like This.

Recent music by artists similar to the ones in a playlist, from Last.fm
and ListenBrainz similarity rather than Spotify's own recommendations.
Artists already in your library are left out. Manual only, not a Cascade
step."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import lastfm.find_more_hidden as find_more_hidden_module
import lastfm.find_more_like_this as find_more_module
from spotify.spotify_client import get_authenticated_client
from web.add_to_playlist import add_to_chosen_playlist
from web.defaults import default_preferences
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, lastfm_configured, needs_spotify

bp = Blueprint("find_more", __name__)

_find_more_job = new_job(
    "find-more",
    [
        "lastfm.find_more_like_this",
        "lastfm.scrobble_history",
        "listenbrainz.listenbrainz_client",
        "playlists.playlist_cache",
        __name__,
    ]
)


def _find_more_heard_playlists(sp) -> list[dict] | None:
    """The playlists whose songs count as heard for Find More Like This
    (Liked Songs always does): your ranking playlists, as saved for Ranking
    Check. None if that's never been saved, which means every playlist."""
    tiers = default_preferences("ranking_check", sp)
    if not tiers:
        return None
    return [t for t in tiers if t.get("id")]


def _run_find_more_scan(
    playlist_ids: list[str], mode: str, years: int | None, max_listeners: int | None, include_known: bool
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        heard = _find_more_heard_playlists(sp)
        result = find_more_module.find_more_like_this(
            sp,
            playlist_ids,
            mode,
            years,
            max_listeners,
            include_known,
            heard_playlist_ids=[t["id"] for t in heard] if heard is not None else None,
            cancel_check=cancel_check,
        )
        result["heard_playlists"] = [t.get("name") or t["id"] for t in heard] if heard is not None else None
        return result

    return target


def _optional_positive_int(name: str) -> tuple[bool, int | None]:
    """(ok, value) for an optional whole-number query arg: blank is
    (True, None), a positive number is (True, n), anything else is
    (False, None)."""
    raw = (request.args.get(name) or "").strip()
    if not raw:
        return True, None
    try:
        value = int(raw)
    except ValueError:
        return False, None
    return (value >= 1), (value if value >= 1 else None)


@bp.route("/find-more")
def picker():
    if not credentials_configured():
        return render_template("find_more.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "find_more.html",
        needs_credentials=False,
        needs_lastfm=not lastfm_configured(),
        logged_in=sp is not None,
        default_years=find_more_module.DEFAULT_YEARS,
        heard_playlists=_find_more_heard_playlists(sp) if sp is not None else None,
        snoozes=find_more_hidden_module.list_snoozes() if sp is not None else [],
        blocked=find_more_hidden_module.list_blocked() if sp is not None else [],
    )


@bp.route("/find-more/unsnooze", methods=["POST"])
@needs_spotify()
def unsnooze(sp):
    # uri as a form field rather than in the path - Spotify uris contain colons.
    uri = request.form.get("uri")
    if uri:
        find_more_hidden_module.unsnooze(uri)
    return redirect(url_for("find_more.picker"))


@bp.route("/find-more/unblock", methods=["POST"])
@needs_spotify()
def unblock(sp):
    key = request.form.get("key")
    if key:
        find_more_hidden_module.unblock(key)
    return redirect(url_for("find_more.picker"))


@bp.route("/find-more/scan")
@needs_spotify(lastfm=True)
def scan(sp):
    playlist_ids = [pid for pid in dict.fromkeys(request.args.getlist("playlist_id")) if pid]
    mode = request.args.get("mode")
    years_ok, years = _optional_positive_int("years")
    listeners_ok, max_listeners = _optional_positive_int("max_listeners")
    if not playlist_ids or mode not in find_more_module.MODES or not years_ok or not listeners_ok:
        return redirect(url_for("find_more.picker"))

    include_known = request.args.get("include_known") == "1"
    return start_job(
        _find_more_job,
        _run_find_more_scan(playlist_ids, mode, years, max_listeners, include_known),
        result_url=url_for("find_more.scan_result"),
        back_url=url_for("find_more.picker"),
        heading="Finding more like this…",
        description="Finding similar artists, then checking Spotify for recent releases. The first run on a playlist takes a minute or two.",
    )


@bp.route("/find-more/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _find_more_job.result
    if result is None:
        return results_gone("find_more.picker")

    return render_template(
        "find_more_result.html",
        result=result,
        snooze_days=find_more_hidden_module.SNOOZE_DAYS,
        target_artists=find_more_module.TARGET_ARTISTS,
    )


@bp.route("/find-more/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    result = _find_more_job.result
    if result is None:
        return results_gone("find_more.picker")

    # Everything the form names is checked against this run's results, so
    # nothing outside them can be added, snoozed or blocked.
    artists_by_key = {a["key"]: a for a in result["artists"]}
    items_by_uri = {}
    for artist in result["artists"]:
        for item in artist.get("tracks") or artist.get("albums") or []:
            items_by_uri[item["uri"]] = {**item, "artist_key": artist["key"]}

    blocked_keys = [k for k in dict.fromkeys(request.form.getlist("block")) if k in artists_by_key]
    snooze_uris = [u for u in dict.fromkeys(request.form.getlist("snooze")) if u in items_by_uri]
    add_uris = [
        u
        for u in dict.fromkeys(request.form.getlist("add"))
        if u in items_by_uri and u not in snooze_uris and items_by_uri[u]["artist_key"] not in blocked_keys
    ]
    if not (add_uris or snooze_uris or blocked_keys):
        return redirect(url_for("find_more.scan_result"))

    done = {"added": 0, "skipped": 0, "local_skipped": 0, "playlist_id": None, "playlist_name": None}
    if add_uris:
        track_uris = add_uris
        if result["mode"] == "albums":
            track_uris = find_more_module.album_track_uris(sp, [items_by_uri[u]["id"] for u in add_uris])
        done = add_to_chosen_playlist(sp, track_uris)
        if done is None:
            return redirect(url_for("find_more.scan_result"))

    snoozed = find_more_hidden_module.snooze(
        [
            {"uri": u, "name": items_by_uri[u]["name"], "artists": items_by_uri[u]["artists"]}
            for u in snooze_uris
        ]
    )
    blocked = find_more_hidden_module.block(
        [{"key": k, "name": artists_by_key[k]["name"]} for k in blocked_keys]
    )
    _find_more_job.result = None

    return render_template(
        "find_more_done.html",
        **done,
        added_albums=len(add_uris) if result["mode"] == "albums" else 0,
        snoozed=snoozed,
        blocked=blocked,
        snooze_days=find_more_hidden_module.SNOOZE_DAYS,
    )
