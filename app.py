from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from flask import Flask, flash, get_template_attribute, jsonify, redirect, render_template, request, session, url_for
import requests
from spotipy import Spotify, SpotifyException
from spotipy.cache_handler import MemoryCacheHandler

from core.background_job import BackgroundJob
import core.cascade_scheduler as cascade_scheduler
import core.listen_through_scheduler as listen_through_scheduler
import core.local_year as local_year
import core.notifications as notifications_module
import core.snapshot_scheduler as snapshot_scheduler
from core.paths import DATA_DIR
import core.settings_store as settings_store
import core.tool_defaults as tool_defaults
from spotify.spotify_client import make_oauth, get_authenticated_client, client_for_token, save_token
from core.sync import apply_diff, get_target_diff
import playlists.cascade as cascade_module
import playlists.diff_snoozes as diff_snoozes_module
import playlists.duplicates as duplicates_module
import playlists.not_duplicates as not_duplicates_module
import playlists.filter_ignores as filter_ignores_module
import playlists.kept_versions as kept_versions_module
import playlists.playlist_cache as playlist_cache_module
import playlists.playlist_filter as playlist_filter_module
import playlists.playlist_cleanup as playlist_cleanup_module
import playlists.playlist_diff as playlist_diff_module
import playlists.playlist_overlap as playlist_overlap_module
import playlists.playlist_prepend as playlist_prepend_module
import playlists.playlist_reorder as playlist_reorder_module
import playlists.playlist_search as playlist_search_module
import playlists.playlist_swap as playlist_swap_module
import playlists.ranking_check as ranking_check_module
import playlists.ranking_dismissals as ranking_dismissals_module
import playlists.removal_history as removal_history_module
import playlists.snapshots as snapshots_module
import playlists.song_details as song_details_module
import playlists.song_facts as song_facts_module
import playlists.year_lists as year_lists_module
import lastfm.album_switches as album_switches_module
import lastfm.find_more_hidden as find_more_hidden_module
import lastfm.find_more_like_this as find_more_module
import lastfm.forgotten_favourites as forgotten_favourites_module
import lastfm.lastfm_client as lastfm_client_module
import lastfm.most_played as most_played_module
import lastfm.old_songs as old_songs_module
import lastfm.scrobble_fixes as scrobble_fixes_module
import lastfm.song_tags as song_tags_module
import listen_through.listing as listen_listing_module
import listen_through.run as listen_run_module
import listen_through.songs as listen_songs_module
import listen_through.store as listen_store_module
import listen_through.swaps as listen_swaps_module
import listen_through.transfer as listen_transfer_module
import listen_through.transitions as listen_transitions_module
import listen_through.views as listen_views_module
import spotify.now_playing as now_playing_module
import spotify.rate_limit as spotify_rate_limit
import visuals.artist_river as artist_river_module
import visuals.listening_shape as listening_shape_module

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
logger = logging.getLogger("app")

# Above this many combined add/remove tracks, skip fetching display names
# up front (that's one extra API request per 50 tracks) and just show
# counts; names can be loaded on demand via /diff/names.
NAME_LOOKUP_THRESHOLD = 200

# The one Spotify account allowed to use the app (see
# _require_owner_session). Per-tool defaults are only ever shown to it.
SPOTIFY_OWNER_ID = os.environ.get("SPOTIFY_OWNER_ID")


def _parse_json_env(name: str):
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Invalid JSON in env var %s", name)
        return None


def _stored_default(tool: str):
    """tool's default playlist selection: whatever was saved from its page
    (settings.json on the volume), else its old DEFAULT_* env var."""
    env_name = tool_defaults.TOOL_ENV_VARS[tool]
    return settings_store.get(f"default:{tool}", lambda: _parse_json_env(env_name))


def _copy_env_settings_into_store() -> None:
    """One-time copy of the settings that used to live only in env vars
    (each tool's DEFAULT_* plus the scheduler times) into settings.json, so
    the env vars can be deleted afterwards. Only fills keys that have never
    been set in the app, so it never overwrites anything saved there - and
    once a key is copied, later changes to its env var are ignored. An env
    value that isn't in a shape the app can use is left uncopied (it still
    works as a fallback) and logged."""
    values = {}
    for tool, env_name in tool_defaults.TOOL_ENV_VARS.items():
        raw = _parse_json_env(env_name)
        if raw is None:
            continue
        try:
            values[f"default:{tool}"] = tool_defaults.validate(tool, raw)
        except ValueError as e:
            logger.warning("Not copying %s into settings: %s", env_name, e)
    values.update(cascade_scheduler.env_settings())
    values.update(snapshot_scheduler.env_settings())
    added = settings_store.seed_missing(values)
    if added:
        logger.info("Copied env var settings into settings.json: %s", ", ".join(added))


_copy_env_settings_into_store()


def _default_preferences(tool: str, sp):
    # No ownership check needed here: _require_owner_session only lets the
    # owner's browser in, and only the owner's token is ever saved.
    if sp is None:
        return None
    return _stored_default(tool)


# Maps a cascade step type to the tool whose default holds that step's
# settings, so the Cascade default only has to name which steps to
# pre-populate and in what order - not repeat their settings.
_CASCADE_STEP_PREF_KEYS = {
    "duplicates": "duplicates",
    "playlist_filter": "playlist_filter",
    "playlist_cleanup": "playlist_cleanup",
    "playlist_diff": "playlist_diff",
    "sync": "liked_songs_sync",
}

# Short names for cascade step types, for the homepage's one-line summary
# of the default Cascade (cascade.html's STEP_DEFS has the full names).
_CASCADE_STEP_LABELS = {
    "duplicates": "Duplicates",
    "playlist_filter": "Filter",
    "playlist_cleanup": "Cleanup",
    "playlist_diff": "Diff",
    "sync": "Sync",
}


def _default_cascade_steps(sp):
    """The Cascade default is just an ordered list of step types, e.g.
    ["playlist_diff", "duplicates"]. Each step's actual config comes from
    that tool's own default, so there's one source of truth per playlist
    selection. A step whose tool has no default is skipped."""
    step_types = _default_preferences("cascade", sp)
    if not step_types:
        return None

    steps = []
    for step_type in step_types:
        pref_key = _CASCADE_STEP_PREF_KEYS.get(step_type)
        base = _stored_default(pref_key) if pref_key else None
        if not base:
            continue
        if step_type == "duplicates":
            steps.append({"type": step_type, "playlists": base})
        else:
            steps.append({"type": step_type, **base})
    return steps or None


app = Flask(__name__)

# Every tool that needs the full listening history says this the same way.
HISTORY_NOTE = (
    "The first run downloads your full listening history, which takes about 20 minutes. "
    "After that it only fetches new plays."
)
app.jinja_env.globals["history_note"] = HISTORY_NOTE


def _load_secret_key() -> str:
    """Signs the session cookie that proves a browser logged in as the
    owner. SECRET_KEY wins if set; otherwise one is generated once and kept
    on the volume, so logins survive redeploys without another env var.
    O_EXCL makes the first writer win if two processes race to create it."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    path = DATA_DIR / ".flask_secret_key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text().strip()
    key = secrets.token_hex(32)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    return key


app.secret_key = _load_secret_key()
app.config.update(
    # Lax keeps the cookie off cross-site POSTs, so another site can't
    # submit forms here as you, while still sending it on Spotify's
    # redirect back to /callback.
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SPOTIFY_REDIRECT_URI", "").startswith("https://"),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)


@app.template_filter("duration")
def _format_duration(duration_ms) -> str:
    if duration_ms is None:
        return ""
    total_seconds = int(duration_ms) // 1000
    return f"{total_seconds // 60}:{total_seconds % 60:02d}"


_JOBS: dict[str, BackgroundJob] = {}


def _new_job(name: str, logger_names: list[str]) -> BackgroundJob:
    """name: what the job is called in its /jobs/<name> address."""
    job = _JOBS[name] = BackgroundJob(logger_names)
    return job


_sync_job = _new_job("sync", ["core.sync", "app"])
_dup_job = _new_job("dup", ["playlists.duplicates", "app"])
_filter_job = _new_job("filter", ["playlists.playlist_filter", "app"])
_cleanup_job = _new_job("cleanup", ["playlists.playlist_cleanup", "app"])
_diff_job = _new_job("diff", ["playlists.playlist_diff", "app"])
_search_job = _new_job("search", ["playlists.playlist_search", "app"])
_prepend_job = _new_job("prepend", ["playlists.playlist_prepend", "app"])
_reorder_job = _new_job("reorder", ["playlists.playlist_reorder", "playlists.playlist_cache", "app"])
_reorder_apply_job = _new_job("reorder-apply", ["playlists.playlist_reorder", "app"])
_cascade_job = _new_job("cascade", ["playlists.playlist_cache", "app"])
_cascade_auto_job = _new_job("cascade-auto", ["core.cascade_scheduler", "playlists.playlist_cache", "app"])
_most_played_job = _new_job("most-played", ["lastfm.most_played", "lastfm.scrobble_history", "app"])
_swap_job = _new_job(
    "swap",
    [
        "playlists.playlist_swap",
        "lastfm.album_switches",
        "lastfm.scrobble_history",
        "playlists.playlist_cache",
        "app",
    ]
)
_fixes_job = _new_job("fixes", ["lastfm.scrobble_fixes", "lastfm.scrobble_history", "app"])
_listen_job = _new_job(
    "listen",
    [
        "listen_through.songs",
        "listen_through.swaps",
        "listen_through.transitions",
        "listen_through.run",
        "playlists.playlist_cache",
        "lastfm.scrobble_history",
        "app",
    ]
)
_forgotten_job = _new_job(
    "forgotten",
    [
        "lastfm.forgotten_favourites",
        "lastfm.most_played",
        "lastfm.scrobble_history",
        "playlists.playlist_cache",
        "app",
    ]
)
_find_more_job = _new_job(
    "find-more",
    [
        "lastfm.find_more_like_this",
        "lastfm.scrobble_history",
        "listenbrainz.listenbrainz_client",
        "playlists.playlist_cache",
        "app",
    ]
)
_old_songs_job = _new_job(
    "old-songs",
    [
        "lastfm.old_songs",
        "lastfm.forgotten_favourites",
        "lastfm.most_played",
        "lastfm.scrobble_history",
        "playlists.playlist_cache",
        "app",
    ]
)
_ranking_job = _new_job(
    "ranking",
    [
        "playlists.ranking_check",
        "playlists.playlist_cache",
        "lastfm.scrobble_history",
        "app",
    ]
)
_overlap_job = _new_job("overlap", ["playlists.playlist_overlap", "playlists.playlist_cache", "app"])
_visuals_job = _new_job(
    "visuals",
    [
        "lastfm.scrobble_history",
        "lastfm.most_played",
        "visuals.album_colours",
        "visuals.artist_river",
        "visuals.listening_shape",
        "app",
    ]
)
_snapshot_job = _new_job("snapshot", ["playlists.snapshots", "playlists.playlist_cache", "core.sync", "app"])
_cascade_run: cascade_module.CascadeRun | None = None

# Gunicorn imports this file as the "app" module (not "__main__"), so it
# always starts the scheduler here. Locally, `python app.py` runs this file
# as "__main__", and app.run(debug=True) below spawns Werkzeug's reloader,
# which re-executes the whole script in a child process with
# WERKZEUG_RUN_MAIN=true - only start the thread there, not in the parent
# watcher process, to avoid a duplicate scheduler.
if __name__ != "__main__" or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
    cascade_scheduler.start_scheduler(_default_cascade_steps)
    snapshot_scheduler.start_scheduler()
    listen_through_scheduler.start_scheduler()


def _credentials_configured() -> bool:
    return bool(
        os.environ.get("SPOTIFY_CLIENT_ID")
        and os.environ.get("SPOTIFY_CLIENT_SECRET")
        and os.environ.get("SPOTIFY_REDIRECT_URI")
    )


# Everything else requires a browser that logged in as SPOTIFY_OWNER_ID.
# The Spotify token itself is shared server-side (the schedulers need it
# with no browser around), so this session check is what stops anyone who
# finds the URL from acting as the owner.
_PUBLIC_ENDPOINTS = {"login", "callback", "logout", "static"}


@app.errorhandler(spotify_rate_limit.RateLimitedTooLong)
def _spotify_rate_limited(exc):
    """A page load hit a Spotify rate limit too long to wait out (jobs show
    the same message on their progress page instead)."""
    message = str(exc)
    if request.method != "GET" or request.path.startswith("/api/"):
        return jsonify({"error": message}), 429
    return render_template("spotify_rate_limited.html", message=message), 429


@app.before_request
def _require_owner_session():
    if request.endpoint in _PUBLIC_ENDPOINTS or not _credentials_configured():
        return None
    if SPOTIFY_OWNER_ID and session.get("user_id") == SPOTIFY_OWNER_ID:
        return None
    if request.method != "GET" or request.path.startswith("/api/"):
        return jsonify({"error": "not_authenticated"}), 401
    if request.endpoint != "home":
        return redirect(url_for("home"))
    return render_template("home.html", needs_credentials=False, logged_in=False, show_menu=False)


def _lastfm_configured() -> bool:
    return bool(os.environ.get("LASTFM_API_KEY") and os.environ.get("LASTFM_USERNAME"))


def _track_labels(sp: Spotify, uris: set[str]) -> list[str]:
    ids = [uri.split(":")[-1] for uri in uris]
    labels = []
    for i in range(0, len(ids), 50):
        batch = sp.tracks(ids[i : i + 50])["tracks"]
        for track in batch:
            if not track:
                continue
            artists = ", ".join(a["name"] for a in track["artists"])
            labels.append(f"{artists} – {track['name']}")
        logger.info("looked up %d/%d track names", min(i + 50, len(ids)), len(ids))
    return sorted(labels)


def _start_job(job: BackgroundJob, target, **page):
    """Starts target on job and returns its progress page. page: what
    progress.html shows. If job is still busy with something else nothing is
    started, and the page says so instead. Asking for the same thing again,
    by reloading the page or a double-click, just carries on following it."""
    page["asked_for"] = (request.full_path, request.form.to_dict(flat=False))
    if job.start(target, page):
        return render_template("progress.html", **page)
    if job.page["asked_for"] == page["asked_for"] and job.status()["status"] != "cancelling":
        return render_template("progress.html", **job.page)
    name = next(name for name, known in _JOBS.items() if known is job)
    return render_template(
        "job_busy.html",
        running=job.page,
        watch_url=url_for("job_progress", name=name),
        back_url=page["back_url"],
    ), 409


@app.route("/jobs/<name>")
def job_progress(name: str):
    """The progress page of whatever a job is doing, or did last."""
    job = _JOBS.get(name)
    if job is None or job.page is None:
        return redirect(url_for("home"))
    return render_template("progress.html", **job.page)


def _run_sync_diff(playlist_id_1: str, playlist_id_2: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return get_target_diff(sp, playlist_id_1, playlist_id_2, cancel_check=cancel_check)

    return target


def _run_duplicate_scan(playlist_ids: list[str]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return duplicates_module.find_duplicates(sp, playlist_ids, cancel_check=cancel_check)

    return target


def _run_playlist_filter_scan(
    playlist_ids: list[str],
    criteria: list[dict],
    destination: dict,
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        resolved = playlist_filter_module.resolve_destination(sp, destination)
        matches = playlist_filter_module.find_matches(
            sp, playlist_ids, criteria, cancel_check=cancel_check
        )

        already_in_destination = 0
        similar_versions: dict = {}
        if resolved["destination_mode"] == "existing":
            logger.info(
                "fetching destination playlist '%s'", resolved["destination_playlist_name"]
            )
            destination_tracks = playlist_filter_module.get_playlist_track_details(
                sp, resolved["destination_playlist_id"], cancel_check=cancel_check
            )
            existing_uris = {t["uri"] for t in destination_tracks}
            before_count = len(matches)
            matches = playlist_filter_module.exclude_existing(matches, existing_uris)
            already_in_destination = before_count - len(matches)
            similar_versions = playlist_filter_module.find_similar_versions(
                matches, destination_tracks
            )

        return filter_ignores_module.apply_to_scan(
            {
                "matches": matches,
                "already_in_destination": already_in_destination,
                "similar_versions": similar_versions,
                **resolved,
            }
        )

    return target


def _run_playlist_cleanup_scan(
    playlist_id: str, field: str, operator: str, value: str, value2: str | None
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        playlist = playlist_cache_module.get_playlist(sp, playlist_id, cancel_check)
        playlist_filter_module.attach_genres(
            sp, playlist["tracks"], [{"field": field}], cancel_check
        )
        removals = playlist_cleanup_module.find_removals_from_tracks(
            playlist["name"], playlist["tracks"], field, operator, value, value2
        )
        return {
            "playlist_id": playlist_id,
            "playlist_name": playlist["name"],
            "removals": removals,
        }

    return target


def _run_playlist_diff_scan(source_ids: list[str], target_ids: list[str]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return playlist_diff_module.find_missing(
            sp, source_ids, target_ids, cancel_check=cancel_check
        )

    return target


def _run_playlist_search_scan(
    include_playlist_ids: list[str],
    criteria: list[dict],
    exclude_playlist_ids: list[str],
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        results = playlist_search_module.search(
            sp,
            include_playlist_ids,
            criteria,
            exclude_playlist_ids=exclude_playlist_ids,
            cancel_check=cancel_check,
        )
        return {"results": results}

    return target


def _run_most_played_scan(entity_type: str, period: str, count: int, criteria: list[dict]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = most_played_module.find_most_played(
            sp, entity_type, period, count, criteria, cancel_check=cancel_check
        )
        return {"entity_type": entity_type, "count": count, **result}

    return target


def _run_forgotten_favourites_scan(min_plays: int, months: int):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = forgotten_favourites_module.find_forgotten_favourites(
            sp, min_plays, months, cancel_check=cancel_check
        )
        return {"min_plays": min_plays, "months": months, **result}

    return target


def _find_more_heard_playlists(sp) -> list[dict] | None:
    """The playlists whose songs count as heard for Find More Like This
    (Liked Songs always does): your ranking playlists, as saved for Ranking
    Check. None if that's never been saved, which means every playlist."""
    tiers = _default_preferences("ranking_check", sp)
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


def _run_old_songs_scan(year: int, count: int, min_plays: int | None, discovered_only: bool):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = old_songs_module.find_old_songs(
            sp, year, count, min_plays, discovered_only, cancel_check=cancel_check
        )
        return {
            "year": year,
            "count": count,
            "min_plays": min_plays,
            "discovered_only": discovered_only,
            **result,
        }

    return target


def _run_ranking_check_scan(tier_ids: list[str], year_id: str, period: str, only_added: bool):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = ranking_check_module.find_inconsistencies(
            sp,
            [{"id": tier_id} for tier_id in tier_ids],
            year_id,
            period,
            only_added,
            ranking_dismissals_module.active(),
            cancel_check=cancel_check,
        )
        ranking_dismissals_module.restore(result["stale_dismissals"])
        return result

    return target


def _run_playlist_overlap(main_id: str, colour_ids: list[str]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return playlist_overlap_module.build(sp, main_id, colour_ids, cancel_check=cancel_check)

    return target


def _run_listening_shape(from_ts: int, to_ts: int, settings: dict):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = listening_shape_module.build(sp, from_ts, to_ts, cancel_check=cancel_check)
        return {"view": "shape", "from_ts": from_ts, "to_ts": to_ts, "settings": settings, **result}

    return target


def _run_colour_month(from_ts: int, to_ts: int, settings: dict):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        # The same plays-with-album-colours Listening Shape draws - the
        # month's tiles are worked out in the browser.
        result = listening_shape_module.build(sp, from_ts, to_ts, cancel_check=cancel_check)
        return {"view": "month", "from_ts": from_ts, "to_ts": to_ts, "settings": settings, **result}

    return target


def _run_artist_river(from_ts: int, to_ts: int, settings: dict):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = artist_river_module.build(sp, from_ts, to_ts, cancel_check=cancel_check)
        return {"view": "river", "from_ts": from_ts, "to_ts": to_ts, "settings": settings, **result}

    return target


def _run_playlist_prepend_scan(source_id: str, destination_id: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return playlist_prepend_module.find_prependable(
            sp, source_id, destination_id, cancel_check=cancel_check
        )

    return target


def _run_playlist_reorder_scan(
    playlist_id: str, mode: str, sort_keys: list[tuple[str, str]], algorithm: str | None
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        playlist = playlist_reorder_module.read_playlist(
            sp, playlist_id, sort_keys if mode == "sort" else None, cancel_check=cancel_check
        )
        seed = playlist_reorder_module.new_seed()
        result = {
            "playlist_id": playlist_id,
            "name": playlist["name"],
            "tracks": playlist["tracks"],
            "uris": [t["uri"] for t in playlist["tracks"]],
            "mode": mode,
            "sort_keys": sort_keys,
            "algorithm": algorithm,
            "seed": seed,
            "description": playlist_reorder_module.describe(mode, sort_keys, algorithm),
        }
        _set_reorder_proposal(result, seed)
        return result

    return target


def _set_reorder_proposal(result: dict, seed: int) -> None:
    result["seed"] = seed
    result["proposal"] = playlist_reorder_module.build_proposal(
        result["tracks"], result["mode"], result["sort_keys"], result["algorithm"], seed
    )


def _run_playlist_reorder_apply(result: dict, destination: str, new_name: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        if destination == "in_place":
            done = playlist_reorder_module.reorder_in_place(
                sp, result["playlist_id"], result["uris"], result["proposal"], cancel_check
            )
            done = {
                "destination": "in_place",
                "playlist_id": result["playlist_id"],
                "name": result["name"],
                **done,
            }
        else:
            done = playlist_reorder_module.write_to_new_playlist(
                sp, new_name, result["tracks"], result["proposal"], cancel_check
            )
            done = {"destination": "new", "playlist_id": done["id"], **done}
        _reorder_job.result = None
        return done

    return target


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


def _run_cascade_prefetch(run: cascade_module.CascadeRun):
    def target(cancel_check):
        global _cascade_run
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        run.prefetch(sp, cancel_check)
        # Only now, so a run that's refused or cancelled leaves the last one alone.
        _cascade_run = run

    return target


def _cascade_step_view(sp: Spotify, run: cascade_module.CascadeRun):
    """Returns (template_name, context) for the current step's result,
    reusing each function's own result template with a cascade banner and
    an apply action pointed at /cascade/step/apply."""
    step = run.current_step
    result = run.scan_current()
    step_type = step["type"]
    banner = {
        "cascade_step": run.index + 1,
        "cascade_total": len(run.steps),
        "cascade_label": cascade_module.STEP_LABELS[step_type],
        "form_action": url_for("cascade_step_apply"),
        "cancel_url": url_for("cascade_picker"),
    }

    if step_type == "duplicates":
        return "duplicates_result.html", {"duplicates": result, **banner}

    if step_type == "playlist_filter":
        destination_label = (
            result["destination_name"]
            if result["destination_mode"] == "new"
            else result["destination_playlist_name"]
        )
        return "playlist_filter_result.html", {
            "matches": result["matches"],
            "destination_label": destination_label,
            "destination_mode": result["destination_mode"],
            "already_in_destination": result["already_in_destination"],
            "ignored_count": result.get("ignored_count", 0),
            "similar_versions": result.get("similar_versions", {}),
            **banner,
        }

    if step_type == "playlist_cleanup":
        return "playlist_cleanup_result.html", {
            "playlist_name": result["playlist_name"],
            "removals": result["removals"],
            **banner,
        }

    if step_type == "playlist_diff":
        return "playlist_diff_result.html", {
            "missing": result["missing"],
            "targets": result["targets"],
            **banner,
        }

    if step_type == "sync":
        to_add, to_remove = result["to_add"], result["to_remove"]
        if len(to_add) + len(to_remove) > NAME_LOOKUP_THRESHOLD:
            return "diff.html", {
                "add_count": len(to_add),
                "remove_count": len(to_remove),
                "names_loaded": False,
                **banner,
            }
        return "diff.html", {
            "add_count": len(to_add),
            "remove_count": len(to_remove),
            "add_labels": _track_labels(sp, to_add),
            "remove_labels": _track_labels(sp, to_remove),
            "names_loaded": True,
            **banner,
        }

    raise ValueError(f"unknown step type {step_type!r}")


@app.route("/health")
def health():
    return "ok", 200


@app.context_processor
def _navigation():
    """Whether base.html shows the Notifications and Menu buttons: only to the
    owner's browser, since every link in them needs it."""
    show_menu = bool(SPOTIFY_OWNER_ID) and session.get("user_id") == SPOTIFY_OWNER_ID
    return {
        "show_menu": show_menu,
        "notification_count": len(_notifications()) if show_menu else 0,
        "new_year_utc_offset": local_year.saved_offset() if show_menu else None,
        "time_zone": local_year.chosen_zone() if show_menu else None,
    }


@app.context_processor
def _theme_for_templates():
    return {
        "theme": _theme(),
        "cover_background": _cover_background(),
        "backgrounds_off": _backgrounds_off(),
    }


def _notifications() -> list[dict]:
    return notifications_module.current(lastfm_ready=_lastfm_configured())


@app.route("/")
def home():
    if not _credentials_configured():
        return render_template("home.html", needs_credentials=True, show_menu=False)

    logged_in = get_authenticated_client() is not None
    return render_template(
        "home.html",
        needs_credentials=False,
        logged_in=logged_in,
        show_menu=logged_in,
        full_screen=_full_screen_settings(),
        lastfm_ready=_lastfm_configured(),
        play_periods=song_details_module.PLAY_PERIODS,
    )


@app.route("/menu")
def menu():
    """Every tool. Opened over the current page by static/menu.js, which asks
    for just the contents (?panel=1); a page of its own without JavaScript."""
    if not _credentials_configured():
        return redirect(url_for("home"))
    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("home"))
    # The same steps /cascade/start-default would run, so the menu only
    # offers Start when there's something runnable.
    runnable = cascade_scheduler.canonicalize_default_cascade(_default_cascade_steps(sp) or [])
    listen_run = listen_run_module.load()
    return render_template(
        "_menu.html" if request.args.get("panel") == "1" else "menu.html",
        listen_run={"total": len(listen_run["songs"]), "started_ago": _ago(listen_run["started_at"])} if listen_run else None,
        cascade_step_labels=[_CASCADE_STEP_LABELS.get(step["type"], step["type"]) for step in runnable],
        prepend_default=_default_preferences("playlist_prepend", sp),
        album_swap_default=_default_preferences("album_swap", sp),
        album_swap_can_detect=_lastfm_configured(),
        album_swap_window=album_switches_module.DEFAULT_WINDOW,
        album_swap_window_label=album_switches_module.WINDOW_LABELS[album_switches_module.DEFAULT_WINDOW],
    )


@app.route("/notifications")
def notifications():
    """What needs doing. Opened over the current page by static/menu.js, like
    the menu; a page of its own without JavaScript."""
    if not _credentials_configured() or get_authenticated_client() is None:
        return redirect(url_for("home"))
    return render_template(
        "_notifications.html" if request.args.get("panel") == "1" else "notifications.html",
        notifications=_notifications(),
        ago=_ago,
    )


@app.route("/api/notifications/count")
def notifications_count():
    return jsonify({"count": len(_notifications())})


# --- Now playing (the homepage) ------------------------------------------
#
# The page polls /api/now-playing, less often in the background, and asks for a
# song's details when it shows a new one. A change to a playlist is only ever sent
# after a confirm step on the page.


def _ranking_tiers() -> list[dict]:
    """Your ranking playlists, best first, as saved for Ranking Check."""
    return [t for t in _stored_default("ranking_check") or [] if t.get("id")]


def _shown_song():
    """(client, track, None) for the song a now playing request is about, or
    (None, None, error response)."""
    sp = get_authenticated_client()
    if sp is None:
        return None, None, (jsonify({"error": "not_authenticated"}), 401)
    track = now_playing_module.shown_track(request.values.get("uri", ""))
    if track is None:
        # Only after a restart: the page asks what's playing again, which
        # makes the song known.
        return None, None, (jsonify({"error": "rotation has restarted since this song was shown. Try again."}), 404)
    return sp, track, None


@app.route("/api/now-playing")
def now_playing_state():
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401
    return jsonify(now_playing_module.get_state(sp))


@app.route("/api/now-playing/song")
def now_playing_song():
    _, track, error = _shown_song()
    if error:
        return error
    tiers = _ranking_tiers()
    year_lists = year_lists_module.linked()
    # Started before reading, so "updating" covers anything it changes after.
    updating = song_details_module.refresh_in_background(
        lambda: get_authenticated_client(long_running=True), tiers, year_lists, _lastfm_configured()
    )
    return jsonify(
        {
            **song_details_module.details(track, tiers, year_lists),
            "artist": (track["artist_names"] or [""])[0],
            "facts": song_facts_module.for_song(track),
            "updating": updating,
        }
    )


@app.route("/api/now-playing/tags")
def now_playing_tags():
    """Apart from the rest of the song's details, since Last.fm can take a
    couple of seconds."""
    _, track, error = _shown_song()
    if error:
        return error
    tags = []
    if _lastfm_configured():
        try:
            tags = song_tags_module.for_song(track)
        except (requests.RequestException, RuntimeError) as exc:
            # Not the message, which can have the API key in it.
            logger.warning("now playing: couldn't get tags for '%s' (%s)", track["name"], type(exc).__name__)
    return jsonify({"tags": tags})


@app.route("/now-playing/control", methods=["POST"])
def now_playing_control():
    control = now_playing_module.CONTROLS.get(request.form.get("action", ""))
    if control is None:
        return jsonify({"error": "Unknown playback action."}), 400
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401
    try:
        control(sp)
    except SpotifyException as exc:
        return jsonify({"error": now_playing_module.playback_error(exc)}), 400
    return jsonify({"ok": True})


@app.route("/now-playing/rank", methods=["POST"])
def now_playing_rank():
    sp, track, error = _shown_song()
    if error:
        return error
    tiers = _ranking_tiers()
    tier_id = request.form.get("tier_id")
    if tier_id not in {t["id"] for t in tiers}:
        return jsonify({"error": "Your ranking playlists have changed. Reload the page."}), 409
    try:
        name = song_details_module.move_to_ranking(sp, track, tiers, tier_id, request.form.getlist("shown_id"))
    except song_details_module.ChangedSinceShown:
        return jsonify({"error": f"{track['name']}'s ranking has changed since this was shown, so nothing was moved."}), 409
    except ValueError:
        return jsonify({"error": "Spotify doesn't let apps move local files."}), 400
    except SpotifyException:
        logger.exception("now playing: ranking '%s' failed", track["name"])
        return jsonify({"error": "Spotify didn't accept all of that. Check which ranking playlists the song is in."}), 502
    return jsonify({"message": f"{track['name']} is now in {name}."})


@app.route("/now-playing/add", methods=["POST"])
def now_playing_add():
    sp, track, error = _shown_song()
    if error:
        return error
    playlist_id = request.form.get("playlist_id", "")
    if not re.fullmatch(r"[A-Za-z0-9]+", playlist_id):
        return jsonify({"error": "Pick a playlist."}), 400
    if playlist_id in {t["id"] for t in _ranking_tiers()}:
        return jsonify({"error": "That's a ranking playlist. Use the ranking buttons instead."}), 400
    if track["is_local"]:
        return jsonify({"error": "Spotify doesn't let apps add local files."}), 400
    try:
        added, name = song_details_module.add_to_playlist(sp, track, playlist_id)
    except SpotifyException as exc:
        logger.exception("now playing: adding '%s' failed", track["name"])
        if exc.http_status in (403, 404):
            return jsonify({"error": "Spotify won't let you add to that playlist."}), 400
        return jsonify({"error": "Spotify didn't accept that. Try again."}), 502
    return jsonify({"message": f"{track['name']} was added to {name}." if added else f"{track['name']} is already in {name}."})


@app.route("/api/playlists")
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


@app.route("/search")
def search_page():
    if not _credentials_configured():
        return render_template("search.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "search.html",
        needs_credentials=False,
        logged_in=sp is not None,
    )


@app.route("/api/search")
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


@app.route("/all-playlists")
def all_playlists_page():
    if not _credentials_configured():
        return render_template("all_playlists.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "all_playlists.html",
        needs_credentials=False,
        logged_in=sp is not None,
    )


@app.route("/login")
def login():
    # Random state, checked in /callback, so a login can only be completed
    # by the browser that started it.
    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state
    return redirect(make_oauth(open_browser=False).get_authorize_url(state=state))


@app.route("/callback")
def callback():
    expected_state = session.pop("oauth_state", None)
    # As bytes, since compare_digest only takes ASCII strings.
    state = request.args.get("state", "").encode()
    if not expected_state or not secrets.compare_digest(state, expected_state.encode()):
        return render_template(
            "login_error.html",
            message="That login link expired or came from a different browser. "
            "Make sure you open the app at the same address as SPOTIFY_REDIRECT_URI.",
        ), 400
    code = request.args.get("code")
    if not code:
        return redirect(url_for("home"))

    # Exchange the code in memory first - only the owner's token is ever
    # written to the shared token file the rest of the app uses.
    cache = MemoryCacheHandler()
    access_token = make_oauth(open_browser=False, cache_handler=cache).get_access_token(
        code, as_dict=False, check_cache=False
    )
    user_id = client_for_token(access_token).current_user()["id"]

    if not SPOTIFY_OWNER_ID:
        return render_template(
            "login_error.html",
            message="This app only lets its owner in, but SPOTIFY_OWNER_ID isn't set.",
            user_id=user_id,
        ), 403
    if user_id != SPOTIFY_OWNER_ID:
        logger.warning("Rejected Spotify login from non-owner account %s", user_id)
        return render_template("login_error.html", message="This app is private."), 403

    save_token(cache.get_cached_token())
    session.clear()
    session["user_id"] = user_id
    session.permanent = True
    return redirect(url_for("home"))


@app.route("/logout")
def logout():
    # Only forgets this browser - the shared token stays so the daily
    # scans and snapshots keep running.
    session.clear()
    return redirect(url_for("home"))


# --- Saved defaults and settings ---------------------------------------

# A saved default is a few hundred bytes; anything far bigger didn't come
# from this app's pages.
_MAX_DEFAULT_BODY = 64 * 1024


@app.route("/defaults/<tool>", methods=["POST"])
def save_default(tool):
    """Saves (or, with a null body, clears) tool's default selection.
    POST + JSON only: the session cookie isn't sent on cross-site POSTs, and
    a cross-site JSON request would need a CORS preflight this app never
    approves - so only the app's own pages can call this."""
    if tool not in tool_defaults.TOOL_ENV_VARS:
        return jsonify({"error": "unknown_tool"}), 404
    if not request.is_json:
        return jsonify({"error": "expected_json"}), 415
    if request.content_length is None or request.content_length > _MAX_DEFAULT_BODY:
        return jsonify({"error": "too_large"}), 413
    try:
        value = tool_defaults.validate(tool, request.get_json())
    except ValueError as e:
        return jsonify({"error": "invalid", "detail": str(e)}), 400
    settings_store.put(f"default:{tool}", value)
    return jsonify({"default": value})


def _parse_hour(raw) -> int:
    try:
        hour = int(raw)
    except (TypeError, ValueError):
        raise ValueError("Pick an hour for every time.")
    if not 0 <= hour <= 23:
        raise ValueError("Hours must be between 0 and 23.")
    return hour


def _cover_background() -> bool:
    """Whether every page's background takes its colours from the cover."""
    return settings_store.get("cover_background", lambda: True)


# The backgrounds a cover can have instead of the glow, by their names in
# static/art_background.js.
BACKGROUNDS = {
    "waves": {"label": "Waves", "hint": "Curved bands, from the top of the cover to the bottom."},
    "blocks": {"label": "Blocks", "hint": "Large blurred shapes in its main colours."},
    "glass": {"label": "Glass", "hint": "The cover as if seen through ribbed glass."},
}


def _backgrounds_off() -> list[str]:
    """Those of BACKGROUNDS turned off in Settings. Covers that suit one get the glow."""
    off = settings_store.get("backgrounds_off") or []
    return [name for name in BACKGROUNDS if name in off]


# dark_media is the media query for the dark styles: dark.css and templates'
# dark_style blocks. cover_theme.js changes it for "cover", whose "all" makes the
# browser load dark.css before drawing the page, so it's ready either way.
THEMES = {
    "system": {"label": "System", "color_scheme": "light dark", "dark_media": "(prefers-color-scheme: dark)"},
    "light": {"label": "Light", "color_scheme": "light", "dark_media": "not all"},
    "dark": {"label": "Dark", "color_scheme": "dark", "dark_media": "all"},
    "cover": {"label": "Album cover", "color_scheme": "light dark", "dark_media": "all"},
}


def _theme() -> dict:
    """The chosen one of THEMES, with its key as "name"."""
    name = settings_store.get("theme")
    if name not in THEMES:
        name = "system"
    return {"name": name, **THEMES[name]}


FULL_SCREEN_LAYOUTS = {"side": "Side by side", "edge": "Edge to edge"}


def _full_screen_settings() -> dict:
    """How the homepage's full-screen view looks: its "layout", one of
    FULL_SCREEN_LAYOUTS, and whether it shows stats and "facts"."""
    layout = settings_store.get("full_screen_layout")
    return {
        "layout": layout if layout in FULL_SCREEN_LAYOUTS else "side",
        "facts": settings_store.get("full_screen_facts", lambda: True),
    }


def _typed_year_lists(form) -> list[dict]:
    return year_lists_module.typed(
        form.getlist("year_list_year"), form.getlist("year_list_id"), form.getlist("year_list_name")
    )


def _parse_settings_form(form) -> dict:
    theme = form.get("theme")
    if theme not in THEMES:
        raise ValueError("Pick a theme.")
    layout = form.get("full_screen_layout")
    if layout not in FULL_SCREEN_LAYOUTS:
        raise ValueError("Pick a full-screen layout.")
    days = cascade_scheduler.schedule_settings()["days"]
    if form.get("cascade_schedule_mode") == "days":
        schedule = {d: _parse_hour(form.get(f"day_hour_{d}")) for d in days if form.get(f"day_{d}") == "on"}
        if not schedule:
            raise ValueError("Pick at least one day, or choose every day.")
    else:
        schedule = {}
    return {
        "theme": theme,
        "cascade_auto_enabled": form.get("cascade_auto_enabled") == "on",
        "cascade_auto_hour": _parse_hour(form.get("cascade_auto_hour")),
        "cascade_auto_schedule": schedule,
        "snapshot_hour": _parse_hour(form.get("snapshot_hour")),
        "cover_background": form.get("cover_background") == "on",
        "backgrounds_off": [name for name in BACKGROUNDS if name not in form.getlist("background")],
        "full_screen_layout": layout,
        "full_screen_facts": form.get("full_screen_facts") == "on",
        local_year.ZONE_KEY: local_year.parse_zone(form.get("time_zone")),
        year_lists_module.KEY: year_lists_module.parse(_typed_year_lists(form)),
    }


@app.route("/settings", methods=["GET", "POST"])
def settings_page():
    error = None
    if request.method == "POST":
        try:
            new_settings = _parse_settings_form(request.form)
        except ValueError as e:
            error = str(e)
        else:
            for key, value in new_settings.items():
                settings_store.put(key, value)
            return redirect(url_for("settings_page", saved=1))
    return render_template(
        "settings.html",
        themes=THEMES,
        cascade=cascade_scheduler.schedule_settings(),
        snapshot_hour=snapshot_scheduler.configured_hour(),
        backgrounds=BACKGROUNDS,
        full_screen=_full_screen_settings(),
        full_screen_layouts=FULL_SCREEN_LAYOUTS,
        # What was filled in, if it couldn't be saved.
        year_lists=_typed_year_lists(request.form) if error else year_lists_module.linked(),
        has_cascade_default=bool(_stored_default("cascade")),
        error=error,
        saved=request.args.get("saved") == "1" and error is None,
    )


@app.route("/settings/new-year-utc-offset", methods=["POST"])
def save_new_year_utc_offset():
    """Sent by static/time_zone.js. JSON only, for the same reason as
    save_default."""
    if not request.is_json:
        return jsonify({"error": "expected_json"}), 415
    try:
        local_year.save_offset(request.get_json())
    except ValueError as e:
        return jsonify({"error": "invalid", "detail": str(e)}), 400
    return jsonify({"ok": True})


# --- Song Facts ---------------------------------------------------------


def _song_facts_page(error: str | None = None, **typed):
    """typed: what was in the form that had an error, to put back in it."""
    return render_template(
        "song_facts.html",
        needs_credentials=not _credentials_configured(),
        songs=song_facts_module.list_songs(),
        max_length=song_facts_module.MAX_FACT_LENGTH,
        error=error,
        typed=typed,
    )


@app.route("/song-facts")
def song_facts_page():
    return _song_facts_page()


@app.route("/song-facts/add", methods=["POST"])
def song_facts_add():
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
    return redirect(url_for("song_facts_page"))


@app.route("/song-facts/edit", methods=["POST"])
def song_facts_edit():
    form = request.form
    title, artist = form.get("title", ""), form.get("artist", "")
    facts = [] if form.get("action") == "delete" else form.get("facts", "").splitlines()
    try:
        song_facts_module.replace(title, artist, facts)
    except ValueError as e:
        return _song_facts_page(str(e), editing=(title, artist), edited=form.get("facts", "")), 400
    flash(f"Saved {title}." if any(f.strip() for f in facts) else f"Deleted the facts for {title}.")
    return redirect(url_for("song_facts_page"))


# --- Liked Songs Sync -------------------------------------------------


@app.route("/liked-songs-sync")
def liked_songs_sync():
    if not _credentials_configured():
        return render_template("liked_songs_sync.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "liked_songs_sync.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=_default_preferences("liked_songs_sync", sp),
    )


@app.route("/liked-songs-sync/diff")
def diff():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    playlist_id_1 = request.args.get("playlist_id_1")
    playlist_id_2 = request.args.get("playlist_id_2")
    if not playlist_id_1 or not playlist_id_2:
        return redirect(url_for("liked_songs_sync"))

    return _start_job(
        _sync_job,
        _run_sync_diff(playlist_id_1, playlist_id_2),
        status_url=url_for("diff_status"),
        cancel_url=url_for("diff_cancel"),
        result_url=url_for("diff_result"),
        back_url=url_for("liked_songs_sync"),
        heading="Refreshing…",
        description="Reading your playlists and Liked Songs. This can take a few minutes for large libraries.",
    )


@app.route("/liked-songs-sync/diff/status")
def diff_status():
    return jsonify(_sync_job.status())


@app.route("/liked-songs-sync/diff/cancel", methods=["POST"])
def diff_cancel():
    _sync_job.cancel()
    return jsonify({"ok": True})


@app.route("/liked-songs-sync/diff/result")
def diff_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    if _sync_job.result is None:
        return redirect(url_for("diff"))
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
        add_labels=_track_labels(sp, to_add),
        remove_labels=_track_labels(sp, to_remove),
        names_loaded=True,
    )


@app.route("/liked-songs-sync/diff/names")
def diff_names():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    if _sync_job.result is None:
        return redirect(url_for("diff"))
    to_add, to_remove = _sync_job.result

    return render_template(
        "diff.html",
        add_count=len(to_add),
        remove_count=len(to_remove),
        add_labels=_track_labels(sp, to_add),
        remove_labels=_track_labels(sp, to_remove),
        names_loaded=True,
    )


@app.route("/liked-songs-sync/apply", methods=["POST"])
def apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    to_add, to_remove = _sync_job.result or (set(), set())
    apply_diff(sp, to_add, to_remove)
    _sync_job.result = None

    return render_template("result.html", added=len(to_add), removed=len(to_remove))


# --- Duplicate Finder ---------------------------------------------------


@app.route("/duplicates")
def duplicates_picker():
    if not _credentials_configured():
        return render_template("duplicates.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "duplicates.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=_default_preferences("duplicates", sp),
        not_duplicates=not_duplicates_module.list_active() if sp is not None else [],
    )


@app.route("/duplicates/unmark", methods=["POST"])
def duplicates_unmark():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    # key as a form field rather than in the path - it's made of Spotify
    # uris, which contain colons.
    key = request.form.get("key")
    if key:
        not_duplicates_module.unmark(key)
    return redirect(url_for("duplicates_picker"))


@app.route("/duplicates/scan")
def duplicates_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    playlist_ids = request.args.getlist("playlist_id")
    if len(playlist_ids) < 2:
        return redirect(url_for("duplicates_picker"))

    return _start_job(
        _dup_job,
        _run_duplicate_scan(playlist_ids),
        status_url=url_for("duplicates_scan_status"),
        cancel_url=url_for("duplicates_scan_cancel"),
        result_url=url_for("duplicates_scan_result"),
        back_url=url_for("duplicates_picker"),
        heading="Scanning for duplicates…",
        description="Reading your playlists to find tracks that appear in more than one. This can take a few minutes for large libraries.",
    )


@app.route("/duplicates/scan/status")
def duplicates_scan_status():
    return jsonify(_dup_job.status())


@app.route("/duplicates/scan/cancel", methods=["POST"])
def duplicates_scan_cancel():
    _dup_job.cancel()
    return jsonify({"ok": True})


@app.route("/duplicates/scan/result")
def duplicates_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    if _dup_job.result is None:
        return redirect(url_for("duplicates_picker"))

    return render_template("duplicates_result.html", duplicates=_dup_job.result)


@app.route("/duplicates/remove", methods=["POST"])
def duplicates_remove():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    removals = duplicates_module.removals_from_form(_dup_job.result or [], request.form)
    history_id = duplicates_module.remove_from_playlists(sp, removals)
    marked = not_duplicates_module.mark(
        duplicates_module.not_duplicates_from_form(_dup_job.result or [], request.form)
    )
    _dup_job.result = None

    return render_template(
        "duplicates_removed.html",
        removed_count=len(removals),
        history_id=history_id,
        marked_count=marked,
    )


# --- Playlist Filter -----------------------------------------------------


@app.route("/playlist-filter")
def playlist_filter_picker():
    if not _credentials_configured():
        return render_template("playlist_filter.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_filter.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=_default_preferences("playlist_filter", sp),
        field_operators=playlist_filter_module.FIELD_OPERATORS,
        current_year=local_year.current_year(),
        filter_ignores=filter_ignores_module.list_active() if sp is not None else [],
    )


@app.route("/playlist-filter/scan")
def playlist_filter_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    playlist_ids = request.args.getlist("playlist_id")
    fields = request.args.getlist("field")
    operators = request.args.getlist("operator")
    values = request.args.getlist("value")
    value2s = request.args.getlist("value2")
    destination_mode = request.args.get("destination_mode")
    destination_playlist_id = request.args.get("destination_playlist_id")
    destination_playlist_name = request.args.get("destination_playlist_name")
    destination_name = request.args.get("destination_name")

    if (
        not playlist_ids
        or not fields
        or len(fields) != len(operators)
        or len(fields) != len(values)
        or len(fields) != len(value2s)
        or any(not v for v in values)
    ):
        return redirect(url_for("playlist_filter_picker"))
    if destination_mode == "existing" and not destination_playlist_id:
        return redirect(url_for("playlist_filter_picker"))
    if destination_mode == "new" and not destination_name:
        return redirect(url_for("playlist_filter_picker"))

    criteria = [
        {"field": f, "operator": o, "value": v, "value2": v2 or None}
        for f, o, v, v2 in zip(fields, operators, values, value2s)
    ]

    destination = {
        "destination_mode": destination_mode,
        "destination_playlist_id": destination_playlist_id,
        "destination_playlist_name": destination_playlist_name,
        "destination_name": destination_name,
    }
    return _start_job(
        _filter_job,
        _run_playlist_filter_scan(playlist_ids, criteria, destination),
        status_url=url_for("playlist_filter_scan_status"),
        cancel_url=url_for("playlist_filter_scan_cancel"),
        result_url=url_for("playlist_filter_scan_result"),
        back_url=url_for("playlist_filter_picker"),
        heading="Scanning playlists…",
        description="Reading your playlists to find matching tracks. This can take a few minutes for large libraries.",
    )


@app.route("/playlist-filter/scan/status")
def playlist_filter_scan_status():
    return jsonify(_filter_job.status())


@app.route("/playlist-filter/scan/cancel", methods=["POST"])
def playlist_filter_scan_cancel():
    _filter_job.cancel()
    return jsonify({"ok": True})


@app.route("/playlist-filter/scan/result")
def playlist_filter_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _filter_job.result
    if result is None:
        return redirect(url_for("playlist_filter_picker"))

    destination_label = (
        result["destination_name"]
        if result["destination_mode"] == "new"
        else result["destination_playlist_name"]
    )

    return render_template(
        "playlist_filter_result.html",
        matches=result["matches"],
        destination_label=destination_label,
        destination_mode=result["destination_mode"],
        already_in_destination=result["already_in_destination"],
        ignored_count=result.get("ignored_count", 0),
        similar_versions=result.get("similar_versions", {}),
    )


@app.route("/playlist-filter/apply", methods=["POST"])
def playlist_filter_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _filter_job.result
    if result is None:
        return redirect(url_for("playlist_filter_picker"))

    ignored_count, ignored = filter_ignores_module.ignore_from_form(result, request.form)
    match_uris = {m["uri"] for m in result["matches"]} - ignored
    selected_uris = [uri for uri in request.form.getlist("track") if uri in match_uris]

    if not selected_uris:
        # "Continue without adding" - don't create an empty new playlist.
        added, skipped, local_skipped = 0, 0, 0
        playlist_id = None
        playlist_name = (
            result["destination_name"]
            if result["destination_mode"] == "new"
            else result["destination_playlist_name"]
        )
    else:
        if result["destination_mode"] == "new":
            playlist_id = playlist_filter_module.create_playlist(sp, result["destination_name"])
            playlist_name = result["destination_name"]
        else:
            playlist_id = result["destination_playlist_id"]
            playlist_name = result["destination_playlist_name"]

        added, skipped, local_skipped = playlist_filter_module.add_tracks_to_playlist(
            sp, playlist_id, selected_uris
        )
    _filter_job.result = None

    return render_template(
        "playlist_filter_done.html",
        added=added,
        skipped=skipped,
        local_skipped=local_skipped,
        ignored_count=ignored_count,
        playlist_id=playlist_id,
        playlist_name=playlist_name,
    )


@app.route("/playlist-filter/unignore", methods=["POST"])
def playlist_filter_unignore():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    playlist_id = request.form.get("playlist_id")
    uri = request.form.get("uri")
    if playlist_id and uri:
        filter_ignores_module.unignore(playlist_id, uri)
    return redirect(url_for("playlist_filter_picker"))


# --- Playlist Cleanup ---------------------------------------------------


@app.route("/playlist-cleanup")
def playlist_cleanup_picker():
    if not _credentials_configured():
        return render_template("playlist_cleanup.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_cleanup.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=_default_preferences("playlist_cleanup", sp),
        field_operators=playlist_cleanup_module.FIELD_OPERATORS,
    )


@app.route("/playlist-cleanup/scan")
def playlist_cleanup_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    playlist_id = request.args.get("playlist_id")
    field = request.args.get("field")
    operator = request.args.get("operator")
    value = request.args.get("value")
    value2 = request.args.get("value2")

    if not playlist_id or not field or not operator or not value:
        return redirect(url_for("playlist_cleanup_picker"))

    return _start_job(
        _cleanup_job,
        _run_playlist_cleanup_scan(playlist_id, field, operator, value, value2),
        status_url=url_for("playlist_cleanup_scan_status"),
        cancel_url=url_for("playlist_cleanup_scan_cancel"),
        result_url=url_for("playlist_cleanup_scan_result"),
        back_url=url_for("playlist_cleanup_picker"),
        heading="Scanning playlist…",
        description="Reading the playlist to find tracks to remove. This can take a few minutes for large playlists.",
    )


@app.route("/playlist-cleanup/scan/status")
def playlist_cleanup_scan_status():
    return jsonify(_cleanup_job.status())


@app.route("/playlist-cleanup/scan/cancel", methods=["POST"])
def playlist_cleanup_scan_cancel():
    _cleanup_job.cancel()
    return jsonify({"ok": True})


@app.route("/playlist-cleanup/scan/result")
def playlist_cleanup_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _cleanup_job.result
    if result is None:
        return redirect(url_for("playlist_cleanup_picker"))

    return render_template(
        "playlist_cleanup_result.html",
        playlist_name=result["playlist_name"],
        removals=result["removals"],
    )


@app.route("/playlist-cleanup/remove", methods=["POST"])
def playlist_cleanup_remove():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _cleanup_job.result
    if result is None:
        return redirect(url_for("playlist_cleanup_picker"))

    removal_uris = {r["uri"] for r in result["removals"]}
    selected_uris = [uri for uri in request.form.getlist("track") if uri in removal_uris]

    history_id = playlist_cleanup_module.remove_tracks(sp, result["playlist_id"], selected_uris)
    playlist_name = result["playlist_name"]
    _cleanup_job.result = None

    return render_template(
        "playlist_cleanup_done.html",
        removed=len(selected_uris),
        playlist_id=result["playlist_id"],
        playlist_name=playlist_name,
        history_id=history_id,
    )


# --- Removal History -------------------------------------------------------
# Every removal Duplicate Finder / Playlist Cleanup (standalone or in a
# Cascade) makes is logged, so tracks can be put back later - usually a
# missing song is only noticed days afterwards in Spotify itself.


@app.route("/removal-history")
def removal_history():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    return render_template(
        "removal_history.html",
        entries=removal_history_module.load_history(),
        max_entries=removal_history_module.MAX_ENTRIES,
    )


@app.route("/removal-history/<entry_id>/restore", methods=["POST"])
def removal_history_restore(entry_id: str):
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    # "all" is the done screen's Undo shortcut; otherwise only the ticked
    # tracks from the history page.
    keys = None if request.form.get("all") else set(request.form.getlist("track"))
    if keys is not None and not keys:
        return redirect(url_for("removal_history"))

    summary = removal_history_module.restore(sp, entry_id, keys)
    return render_template("removal_history_restored.html", summary=summary)


# --- Snapshots -------------------------------------------------------------
# Daily copies of every playlist you own plus Liked Songs (see
# core/snapshot_scheduler.py), to see what's changed since and put tracks -
# or a whole playlist - back. One background job runs the read-only
# compare/"Snapshot now" work and the restore/rollback writes; its result is
# tagged with "kind" so each result page only picks up its own.


def _run_take_snapshots():
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = snapshots_module.take_snapshots(sp, cancel_check)
        snapshot_scheduler.mark_worked()
        return {"kind": "run", **result}

    return target


def _run_snapshot_compare(playlist_id: str, snapshot_id: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return {"kind": "compare", **snapshots_module.compare(sp, playlist_id, snapshot_id, cancel_check)}

    return target


def _run_snapshot_restore(playlist_id: str, snapshot_id: str, indices: set[int]):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return {"kind": "restore", **snapshots_module.restore(sp, playlist_id, snapshot_id, indices)}

    return target


def _run_snapshot_rollback(playlist_id: str, snapshot_id: str, signature: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return {"kind": "rollback", **snapshots_module.rollback(sp, playlist_id, snapshot_id, signature)}

    return target


def _snapshot_job_result(kind: str, playlist_id: str | None = None, snapshot_id: str | None = None):
    result = _snapshot_job.result
    if not result or result.get("kind") != kind:
        return None
    if playlist_id is not None and result.get("playlist_id") != playlist_id:
        return None
    if snapshot_id is not None and result["snapshot"]["id"] != snapshot_id:
        return None
    return result


def _start_snapshot_job(target, heading: str, description: str, result_url: str):
    return _start_job(
        _snapshot_job,
        target,
        status_url=url_for("snapshots_job_status"),
        cancel_url=url_for("snapshots_job_cancel"),
        result_url=result_url,
        back_url=url_for("snapshots_page"),
        heading=heading,
        description=description,
    )


@app.route("/snapshots")
def snapshots_page():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    return render_template(
        "snapshots.html",
        playlists=snapshots_module.list_playlists(),
        last_run=snapshot_scheduler.read_last_run(),
        hour=snapshot_scheduler.configured_hour(),
        retention_days=snapshots_module.RETENTION_DAYS,
    )


@app.route("/snapshots/job/status")
def snapshots_job_status():
    return jsonify(_snapshot_job.status())


@app.route("/snapshots/job/cancel", methods=["POST"])
def snapshots_job_cancel():
    _snapshot_job.cancel()
    return jsonify({"ok": True})


@app.route("/snapshots/run", methods=["POST"])
def snapshots_run():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    return _start_snapshot_job(
        _run_take_snapshots(),
        "Taking snapshots…",
        "Checking every playlist you own plus Liked Songs, and saving a snapshot of any that changed.",
        url_for("snapshots_run_result"),
    )


@app.route("/snapshots/run/result")
def snapshots_run_result():
    result = _snapshot_job_result("run")
    if result is None:
        return redirect(url_for("snapshots_page"))
    return render_template("snapshots_run_done.html", result=result)


@app.route("/snapshots/<playlist_id>/<snapshot_id>")
def snapshot_compare(playlist_id: str, snapshot_id: str):
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    if snapshots_module.load_snapshot(playlist_id, snapshot_id) is None:
        return redirect(url_for("snapshots_page"))

    return _start_snapshot_job(
        _run_snapshot_compare(playlist_id, snapshot_id),
        "Comparing with now…",
        "Reading the playlist as it is now to see what's changed since the snapshot.",
        url_for("snapshot_compare_result", playlist_id=playlist_id, snapshot_id=snapshot_id),
    )


@app.route("/snapshots/<playlist_id>/<snapshot_id>/compare")
def snapshot_compare_result(playlist_id: str, snapshot_id: str):
    result = _snapshot_job_result("compare", playlist_id, snapshot_id)
    if result is None:
        return redirect(url_for("snapshot_compare", playlist_id=playlist_id, snapshot_id=snapshot_id))

    return render_template(
        "snapshot_compare.html",
        result=result,
        liked=playlist_id == snapshots_module.LIKED_SONGS_ID,
        same_order=[t["uri"] for t in result["snapshot"]["tracks"]]
        == [t["uri"] for t in result["current_tracks"]],
    )


@app.route("/snapshots/<playlist_id>/<snapshot_id>/restore", methods=["POST"])
def snapshot_restore(playlist_id: str, snapshot_id: str):
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    indices = {int(i) for i in request.form.getlist("track") if i.isdigit()}
    if not indices or snapshots_module.load_snapshot(playlist_id, snapshot_id) is None:
        return redirect(url_for("snapshot_compare_result", playlist_id=playlist_id, snapshot_id=snapshot_id))

    return _start_snapshot_job(
        _run_snapshot_restore(playlist_id, snapshot_id, indices),
        "Restoring tracks…",
        "Checking which of the selected tracks are still missing and adding them back.",
        url_for("snapshot_applied"),
    )


@app.route("/snapshots/<playlist_id>/<snapshot_id>/rollback")
def snapshot_rollback_confirm(playlist_id: str, snapshot_id: str):
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    # The plan is worked out from the comparison just shown, so there's no
    # second read of the playlist here; applying it re-reads and checks
    # nothing's changed in between.
    result = _snapshot_job_result("compare", playlist_id, snapshot_id)
    if result is None:
        return redirect(url_for("snapshot_compare", playlist_id=playlist_id, snapshot_id=snapshot_id))

    plan = snapshots_module.plan_rollback(
        playlist_id, result["snapshot"]["tracks"], result["current_tracks"]
    )
    return render_template(
        "snapshot_rollback.html",
        result=result,
        plan=plan,
        liked=playlist_id == snapshots_module.LIKED_SONGS_ID,
    )


@app.route("/snapshots/<playlist_id>/<snapshot_id>/rollback", methods=["POST"])
def snapshot_rollback(playlist_id: str, snapshot_id: str):
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    signature = request.form.get("signature", "")
    if not signature or snapshots_module.load_snapshot(playlist_id, snapshot_id) is None:
        return redirect(url_for("snapshots_page"))

    return _start_snapshot_job(
        _run_snapshot_rollback(playlist_id, snapshot_id, signature),
        "Rolling back…",
        "Saving a snapshot of the playlist as it is now, then rolling it back. Don't close this page.",
        url_for("snapshot_applied"),
    )


@app.route("/snapshots/applied")
def snapshot_applied():
    result = _snapshot_job_result("restore") or _snapshot_job_result("rollback")
    if result is None:
        return redirect(url_for("snapshots_page"))
    return render_template(
        "snapshot_applied.html",
        result=result,
        liked=result["playlist_id"] == snapshots_module.LIKED_SONGS_ID,
    )


# --- Playlist Diff -------------------------------------------------------


@app.route("/playlist-diff")
def playlist_diff_picker():
    if not _credentials_configured():
        return render_template("playlist_diff.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_diff.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=_default_preferences("playlist_diff", sp),
        snoozes=diff_snoozes_module.list_active() if sp is not None else [],
    )


@app.route("/playlist-diff/unsnooze", methods=["POST"])
def playlist_diff_unsnooze():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    # uri as a form field rather than in the path - Spotify uris contain colons.
    uri = request.form.get("uri")
    if uri:
        diff_snoozes_module.unsnooze(uri)
    return redirect(url_for("playlist_diff_picker"))


@app.route("/playlist-diff/scan")
def playlist_diff_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    source_ids = request.args.getlist("source_id")
    target_ids = request.args.getlist("target_id")
    if not source_ids or not target_ids:
        return redirect(url_for("playlist_diff_picker"))

    return _start_job(
        _diff_job,
        _run_playlist_diff_scan(source_ids, target_ids),
        status_url=url_for("playlist_diff_scan_status"),
        cancel_url=url_for("playlist_diff_scan_cancel"),
        result_url=url_for("playlist_diff_scan_result"),
        back_url=url_for("playlist_diff_picker"),
        heading="Scanning playlists…",
        description="Reading your playlists to find missing tracks. This can take a few minutes for large libraries.",
    )


@app.route("/playlist-diff/scan/status")
def playlist_diff_scan_status():
    return jsonify(_diff_job.status())


@app.route("/playlist-diff/scan/cancel", methods=["POST"])
def playlist_diff_scan_cancel():
    _diff_job.cancel()
    return jsonify({"ok": True})


@app.route("/playlist-diff/scan/result")
def playlist_diff_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _diff_job.result
    if result is None:
        return redirect(url_for("playlist_diff_picker"))

    return render_template(
        "playlist_diff_result.html",
        missing=result["missing"],
        targets=result["targets"],
    )


@app.route("/playlist-diff/add", methods=["POST"])
def playlist_diff_add():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _diff_job.result
    if result is None:
        return redirect(url_for("playlist_diff_picker"))

    additions = playlist_diff_module.additions_from_form(result, request.form)

    added_counts = playlist_diff_module.add_to_playlists(sp, additions)
    snoozed = diff_snoozes_module.snooze(playlist_diff_module.snoozes_from_form(result, request.form))
    targets_by_id = {t["id"]: t["name"] for t in result["targets"]}
    added_summary = [
        {"id": pid, "name": targets_by_id[pid], "added": counts["added"], "local_skipped": counts["local_skipped"]}
        for pid, counts in added_counts.items()
    ]
    _diff_job.result = None

    return render_template(
        "playlist_diff_done.html",
        added_summary=added_summary,
        snoozed=snoozed,
        snooze_days=diff_snoozes_module.SNOOZE_DAYS,
    )


# --- Playlist Search ------------------------------------------------------
# Standalone search: matches criteria across one or more playlists,
# optionally excluding tracks already in other playlists (even a different
# version of the same song). Intentionally not a Cascade step and doesn't
# share picker/apply state with Playlist Filter, though it reuses its
# generic create/add-tracks helpers same as Playlist Diff does.


@app.route("/playlist-search")
def playlist_search_picker():
    if not _credentials_configured():
        return render_template("playlist_search.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_search.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=_default_preferences("playlist_search", sp),
        field_operators=playlist_search_module.FIELD_OPERATORS,
    )


@app.route("/playlist-search/scan")
def playlist_search_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    playlist_ids = request.args.getlist("playlist_id")
    fields = request.args.getlist("field")
    operators = request.args.getlist("operator")
    values = request.args.getlist("value")
    value2s = request.args.getlist("value2")
    exclude_playlist_ids = request.args.getlist("exclude_playlist_id")

    if (
        not playlist_ids
        or not fields
        or len(fields) != len(operators)
        or len(fields) != len(values)
        or len(fields) != len(value2s)
        or any(not v for v in values)
    ):
        return redirect(url_for("playlist_search_picker"))

    criteria = [
        {"field": f, "operator": o, "value": v, "value2": v2 or None}
        for f, o, v, v2 in zip(fields, operators, values, value2s)
    ]

    return _start_job(
        _search_job,
        _run_playlist_search_scan(playlist_ids, criteria, exclude_playlist_ids),
        status_url=url_for("playlist_search_scan_status"),
        cancel_url=url_for("playlist_search_scan_cancel"),
        result_url=url_for("playlist_search_scan_result"),
        back_url=url_for("playlist_search_picker"),
        heading="Searching playlists…",
        description="Reading your playlists to find matching tracks. This can take a few minutes for large libraries.",
    )


@app.route("/playlist-search/scan/status")
def playlist_search_scan_status():
    return jsonify(_search_job.status())


@app.route("/playlist-search/scan/cancel", methods=["POST"])
def playlist_search_scan_cancel():
    _search_job.cancel()
    return jsonify({"ok": True})


@app.route("/playlist-search/scan/result")
def playlist_search_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _search_job.result
    if result is None:
        return redirect(url_for("playlist_search_picker"))

    return render_template("playlist_search_result.html", results=result["results"])


@app.route("/playlist-search/apply", methods=["POST"])
def playlist_search_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _search_job.result
    if result is None:
        return redirect(url_for("playlist_search_picker"))

    result_uris = {t["uri"] for t in result["results"]}
    selected_uris = [uri for uri in request.form.getlist("track") if uri in result_uris]
    if not selected_uris:
        return redirect(url_for("playlist_search_scan_result"))

    destination_mode = request.form.get("destination_mode")
    if destination_mode == "new":
        destination_name = request.form.get("destination_name", "").strip()
        if not destination_name:
            return redirect(url_for("playlist_search_scan_result"))
        playlist_id = playlist_filter_module.create_playlist(sp, destination_name)
        playlist_name = destination_name
    else:
        playlist_id = request.form.get("destination_playlist_id")
        playlist_name = request.form.get("destination_playlist_name")
        if not playlist_id:
            return redirect(url_for("playlist_search_scan_result"))

    added, skipped, local_skipped = playlist_filter_module.add_tracks_to_playlist(
        sp, playlist_id, selected_uris
    )
    _search_job.result = None

    return render_template(
        "playlist_search_done.html",
        added=added,
        skipped=skipped,
        local_skipped=local_skipped,
        playlist_id=playlist_id,
        playlist_name=playlist_name,
    )


# --- Album Swap -------------------------------------------------------------
# Once a single already sitting on some playlists gets a full album release,
# find every playlist track that's still the single version and swap it for
# the matching album version, in the same position it occupied.


@app.route("/album-swap")
def album_swap_picker():
    if not _credentials_configured():
        return render_template("album_swap.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "album_swap.html",
        needs_credentials=False,
        needs_lastfm=not _lastfm_configured(),
        logged_in=sp is not None,
        default_prefs=_default_preferences("album_swap", sp),
        detect_windows=album_switches_module.WINDOWS,
        default_detect_window=album_switches_module.DEFAULT_WINDOW,
        kept_versions=kept_versions_module.list_active() if sp is not None else [],
    )


@app.route("/album-swap/unkeep", methods=["POST"])
def album_swap_unkeep():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    uri = request.form.get("uri")
    if uri:
        kept_versions_module.unkeep(uri)
    return redirect(url_for("album_swap_picker"))


@app.route("/api/search-albums")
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


@app.route("/api/recent-albums")
def api_recent_albums():
    if not _lastfm_configured():
        return jsonify([])

    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401

    return jsonify(most_played_module.find_recent_released_albums(sp))


@app.route("/api/album-tracks")
def api_album_tracks():
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401

    album_id = request.args.get("album_id", "").strip()
    if not album_id:
        return jsonify({"error": "missing_album_id"}), 400

    return jsonify(playlist_swap_module.get_album_tracks(sp, album_id))


@app.route("/album-swap/scan")
def album_swap_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    album_id = request.args.get("album_id", "").strip()
    playlist_ids = request.args.getlist("playlist_id")
    if not album_id or not playlist_ids:
        return redirect(url_for("album_swap_picker"))

    return _start_job(
        _swap_job,
        _run_album_swap_scan(album_id, playlist_ids),
        status_url=url_for("album_swap_scan_status"),
        cancel_url=url_for("album_swap_scan_cancel"),
        result_url=url_for("album_swap_scan_result"),
        back_url=url_for("album_swap_picker"),
        heading="Scanning playlists…",
        description="Reading your playlists to find single versions to swap for the album version. This can take a few minutes for large libraries.",
    )


@app.route("/album-swap/detect")
def album_swap_detect():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("album_swap_picker"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    window = request.args.get("window", album_switches_module.DEFAULT_WINDOW)
    playlist_ids = request.args.getlist("playlist_id")
    if window not in album_switches_module.WINDOW_LABELS or not playlist_ids:
        return redirect(url_for("album_swap_picker"))

    return _start_job(
        _swap_job,
        _run_album_switch_detect(window, playlist_ids),
        status_url=url_for("album_swap_scan_status"),
        cancel_url=url_for("album_swap_scan_cancel"),
        result_url=url_for("album_swap_scan_result"),
        back_url=url_for("album_swap_picker"),
        heading="Detecting switched albums…",
        description="Finding songs you've moved from the single to the album, then checking your playlists for the singles. " + HISTORY_NOTE,
    )


@app.route("/album-swap/scan/status")
def album_swap_scan_status():
    return jsonify(_swap_job.status())


@app.route("/album-swap/scan/cancel", methods=["POST"])
def album_swap_scan_cancel():
    _swap_job.cancel()
    return jsonify({"ok": True})


@app.route("/album-swap/scan/result")
def album_swap_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _swap_job.result
    if result is None:
        return redirect(url_for("album_swap_picker"))

    return render_template(
        "album_swap_result.html",
        album=result["album"],
        albums=result["albums"],
        swaps=result["swaps"],
        detected=result.get("detected"),
        other_albums=result.get("other_albums", 0),
        window_label=result.get("window_label"),
    )


@app.route("/album-swap/apply", methods=["POST"])
def album_swap_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _swap_job.result
    if result is None:
        return redirect(url_for("album_swap_picker"))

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
        return redirect(url_for("album_swap_scan_result"))

    for swap in kept.values():
        kept_versions_module.keep(swap)

    summary = playlist_swap_module.apply_swaps(sp, selected)
    _swap_job.result = None

    # The swapped songs' scrobbles are probably still filed under the
    # single on Last.fm - put them on the Scrobble Fixes list. The swap
    # itself has already happened, so a failure here shouldn't hide that.
    fixes_added = 0
    if _lastfm_configured():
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


# --- Scrobble Fixes ---------------------------------------------------------
# Songs whose Last.fm scrobbles are filed under a single or EP although
# they're on a full album. Last.fm's API can't edit scrobbles, so this keeps
# the worklist (saved on the volume, so a scan on a phone is still there at a
# computer) and mirrors each edit into the local history once it's done.


@app.route("/scrobble-fixes")
def scrobble_fixes_page():
    if not _credentials_configured():
        return render_template("scrobble_fixes.html", needs_credentials=True)

    lastfm_ready = _lastfm_configured()
    return render_template(
        "scrobble_fixes.html",
        needs_credentials=False,
        needs_lastfm=not lastfm_ready,
        fixes=scrobble_fixes_module.view() if lastfm_ready else None,
        threshold_percent=round(scrobble_fixes_module.COVERAGE_THRESHOLD * 100),
    )


@app.route("/scrobble-fixes/scan")
def scrobble_fixes_scan():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("scrobble_fixes_page"))

    # "Saved lookups only" makes no Spotify calls, so it needs no Spotify login.
    cache_only = request.args.get("cached") == "1"
    if not cache_only and get_authenticated_client() is None:
        return redirect(url_for("login"))

    def target(cancel_check):
        sp = None if cache_only else get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return scrobble_fixes_module.scan(sp, cancel_check, cache_only=cache_only)

    return _start_job(
        _fixes_job,
        target,
        status_url=url_for("scrobble_fixes_job_status"),
        cancel_url=url_for("scrobble_fixes_job_cancel"),
        result_url=url_for("scrobble_fixes_job_result"),
        back_url=url_for("scrobble_fixes_page"),
        heading="Looking for scrobbles to fix…",
        description=(
            "Checking saved Spotify lookups. This makes no new Spotify requests."
            if cache_only
            else "Checking Spotify for singles on albums you've mostly played. The first run can take an hour or more. Results are saved as it goes, so it's safe to cancel."
        ),
    )


@app.route("/scrobble-fixes/verify", methods=["POST"])
def scrobble_fixes_verify():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("scrobble_fixes_page"))

    key = request.form.get("key", "")
    if scrobble_fixes_module.get(key) is None:
        return redirect(url_for("scrobble_fixes_page"))

    return _start_job(
        _fixes_job,
        lambda cancel_check: scrobble_fixes_module.verify(key, cancel_check),
        status_url=url_for("scrobble_fixes_job_status"),
        cancel_url=url_for("scrobble_fixes_job_cancel"),
        result_url=url_for("scrobble_fixes_job_result"),
        back_url=url_for("scrobble_fixes_page"),
        heading="Checking Last.fm…",
        description="Re-reading this song's scrobbles from Last.fm to see where they're filed now. A song you've played for years can take a few minutes.",
    )


@app.route("/scrobble-fixes/job/status")
def scrobble_fixes_job_status():
    return jsonify(_fixes_job.status())


@app.route("/scrobble-fixes/job/cancel", methods=["POST"])
def scrobble_fixes_job_cancel():
    _fixes_job.cancel()
    return jsonify({"ok": True})


@app.route("/scrobble-fixes/job/result")
def scrobble_fixes_job_result():
    result = _fixes_job.result
    _fixes_job.result = None
    if result is not None:
        if "message" in result:
            flash(result["message"])
        else:
            note = ""
            if result.get("skipped"):
                note = f" {result['skipped']} artists have no saved Spotify lookup yet; a full scan will check them."
            flash(
                f"Found {result['found']} song{'s' if result['found'] != 1 else ''} to fix"
                f" ({result['added']} new)." + note
            )
    return redirect(url_for("scrobble_fixes_page"))


@app.route("/scrobble-fixes/<action>", methods=["POST"])
def scrobble_fixes_action(action):
    handlers = {
        "mark-fixed": scrobble_fixes_module.mark_fixed,
        "dismiss": scrobble_fixes_module.dismiss,
        "restore": scrobble_fixes_module.restore,
    }
    if action not in handlers:
        return redirect(url_for("scrobble_fixes_page"))

    # The page posts these in the background (so it doesn't reload) and asks
    # for JSON; a plain form post still redirects back with a flash message.
    wants_json = request.headers.get("X-Requested-With") == "fetch"
    key = request.form.get("key", "")
    item = scrobble_fixes_module.get(key)
    if item is None:
        if wants_json:
            return jsonify({"ok": False, "message": "That song isn't on the list any more."}), 404
        return redirect(url_for("scrobble_fixes_page"))

    handlers[action](key)
    label = f"{item['artist']} - {item['name']}"
    message = {
        "mark-fixed": f"{label} marked as fixed.",
        "dismiss": f"{label} dismissed - it's left on the single.",
        "restore": f"{label} is back on the to-fix list.",
    }[action]
    if wants_json:
        fix_row = get_template_attribute("_scrobble_fix_row.html", "fix_row")
        updated = scrobble_fixes_module.view_item(key)
        return jsonify(
            {
                "ok": True,
                "message": message,
                "state": updated["state"],
                "html": str(fix_row(updated)),
                "counts": scrobble_fixes_module.counts(),
            }
        )
    flash(message)
    return redirect(url_for("scrobble_fixes_page"))


# --- Listen Through ----------------------------------------------------------
# Hear a large part of the library once, in one shuffled order. This is the
# song list: pick the source playlists, tick which of a few artists' songs
# to keep, and see what's left once the same song on different releases is
# collapsed to one. Nothing here changes a playlist.

LISTEN_PAGE_SIZE = 100


def _owned_playlists(sp: Spotify) -> list[dict]:
    """The playlists the user owns or collaborates on - the ones whose songs
    Spotify lets the app read - as [{"id", "name", "total"}], by name."""
    me = sp.current_user()["id"]
    playlists = []
    results = sp.current_user_playlists(limit=50)
    while results:
        for playlist in results["items"]:
            if playlist["owner"]["id"] == me or playlist.get("collaborative"):
                playlists.append(
                    {
                        "id": playlist["id"],
                        "name": playlist["name"],
                        "total": playlist_cache_module.listing_info(playlist)["total"],
                    }
                )
        results = sp.next(results) if results.get("next") else None
    return sorted(playlists, key=lambda p: p["name"].casefold())


@app.route("/listen-through")
def listen_through_page():
    if not _credentials_configured():
        return render_template("listen_through.html", needs_credentials=True)
    if not _lastfm_configured():
        return render_template("listen_through.html", needs_credentials=False, needs_lastfm=True)
    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    # With a listen-through under way, the setup can still be opened to
    # change the song list (then applied without losing progress). Which of
    # the two pages shows is remembered, so pages that send you back here
    # keep you in the setup while you're changing it.
    if request.args.get("setup") == "1":
        session["listen_setup"] = True
    elif request.args.get("setup") == "0":
        session.pop("listen_setup", None)
    run = listen_run_module.load()
    if run is not None and not session.get("listen_setup"):
        return _listen_run_page(run)
    run_counts = listen_run_module.progress(run)["counts"] if run is not None else None

    state = listen_store_module.load()
    pool = listen_songs_module.load_pool()
    chosen = set(state["playlist_ids"])
    playlists = [{**p, "selected": p["id"] in chosen} for p in _owned_playlists(sp)]
    built_ids = {s["id"] for s in pool["sources"]} if pool else set()
    wanted_ids = chosen | ({listen_songs_module.LIKED_SONGS_ID} if state["liked"] else set())
    current = listen_listing_module.current(pool, state) if pool else None
    return render_template(
        "listen_through.html",
        needs_credentials=False,
        needs_lastfm=False,
        playlists=playlists,
        state=state,
        pool=pool,
        sources_changed=pool is not None and built_ids != wanted_ids,
        songs=current["view"] if current else None,
        swaps=listen_swaps_module.summary([t["uri"] for t in pool["tracks"] if t["is_local"]]) if current else None,
        transitions=listen_transitions_module.summary(current["pairs"], current["chains"]) if current else None,
        pairs_built=listen_transitions_module.load() is not None,
        up_next_size=listen_run_module.UP_NEXT_SIZE,
        reviews=listen_songs_module.artist_review(pool, state) if pool else [],
        run_counts=run_counts,
    )


@app.route("/listen-through/sources", methods=["POST"])
def listen_through_sources():
    listen_store_module.set_sources(request.form.getlist("playlist_id"), "liked" in request.form)
    if request.form.get("then") == "build":
        return redirect(url_for("listen_through_build"))
    flash("Sources saved. Build the song list to read them.")
    return redirect(url_for("listen_through_page"))


@app.route("/listen-through/build")
def listen_through_build():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("listen_through_page"))
    if get_authenticated_client() is None:
        return redirect(url_for("login"))
    if not listen_store_module.load()["playlist_ids"] and not listen_store_module.load()["liked"]:
        flash("Choose at least one source first.")
        return redirect(url_for("listen_through_page"))

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return listen_songs_module.build_pool(sp, listen_store_module.load(), cancel_check)

    return _start_job(
        _listen_job,
        target,
        status_url=url_for("listen_through_job_status"),
        cancel_url=url_for("listen_through_job_cancel"),
        result_url=url_for("listen_through_job_result"),
        back_url=url_for("listen_through_page"),
        heading="Building the song list…",
        description=(
            "Reading your sources and counting plays. Nothing is changed in Spotify."
        ),
    )


@app.route("/listen-through/job/status")
def listen_through_job_status():
    return jsonify(_listen_job.status())


@app.route("/listen-through/job/cancel", methods=["POST"])
def listen_through_job_cancel():
    _listen_job.cancel()
    return jsonify({"ok": True})


@app.route("/listen-through/job/result")
def listen_through_job_result():
    result = _listen_job.result
    _listen_job.result = None
    if result is not None and "message" in result:
        flash(result["message"])
    elif result is not None:
        message = f"Read {result['tracks']:,} songs from {result['sources']} sources."
        if result["missing"]:
            message += f" {result['missing']} chosen playlist(s) are no longer in your library and were skipped."
        flash(message)
    return redirect(url_for("listen_through_page"))


@app.route("/api/listen-through/artists")
def api_listen_through_artists():
    pool = listen_songs_module.load_pool()
    if pool is None:
        return jsonify([])
    return jsonify(listen_songs_module.suggest_artists(pool, request.args.get("q", "")))


@app.route("/listen-through/artists/add", methods=["POST"])
def listen_through_artist_add():
    typed = request.form.get("name", "").strip()
    pool = listen_songs_module.load_pool()
    if pool is None:
        flash("Build the song list first, so there are artists to find.")
    elif not typed:
        flash("Type an artist's name.")
    elif (name := listen_songs_module.find_artist(pool, typed)) is None:
        similar = [a["name"] for a in listen_songs_module.suggest_artists(pool, typed, limit=5)]
        flash(
            f"No artist called {typed} in the song list."
            + (f" Did you mean {', '.join(similar)}?" if similar else "")
        )
    else:
        listen_store_module.add_artist(name)
        flash(f"{name} added - tick the songs to keep.")
    return redirect(url_for("listen_through_page") + "#artists")


@app.route("/listen-through/artists/remove", methods=["POST"])
def listen_through_artist_remove():
    name = request.form.get("name", "")
    listen_store_module.remove_artist(name)
    flash(f"{name} is no longer filtered - all their songs are in the list.")
    return redirect(url_for("listen_through_page") + "#artists")


@app.route("/listen-through/picks", methods=["POST"])
def listen_through_picks():
    # "shown" is every song in the form, "tick" the ones ticked - an
    # unticked box isn't submitted, so both are needed to save an untick.
    ticked = set(request.form.getlist("tick"))
    listen_store_module.set_picks({key: key in ticked for key in request.form.getlist("shown")})
    anchor = request.form.get("anchor", "artists")
    return redirect(url_for("listen_through_page") + "#" + anchor)


@app.route("/listen-through/import", methods=["POST"])
def listen_through_import():
    try:
        picks = listen_songs_module.parse_picks(request.form.get("picks", ""))
    except ValueError as exc:
        flash(f"Couldn't import: {exc}")
        return redirect(url_for("listen_through_page") + "#artists")
    listen_store_module.set_picks(picks)
    pool = listen_songs_module.load_pool()
    matched = 0
    if pool is not None:
        state = listen_store_module.load()
        matched = sum(
            1 for review in listen_songs_module.artist_review(pool, state) for r in review["rows"] if r["key"] in picks
        )
    flash(
        f"Imported {len(picks)} picks ({sum(picks.values())} ticked); {matched} match songs by the artists "
        "listed below." if pool is not None else f"Imported {len(picks)} picks."
    )
    return redirect(url_for("listen_through_page") + "#artists")


@app.route("/listen-through/export")
def listen_through_export():
    data = listen_transfer_module.export()
    name = "listen-through-backup" if data["run"] else "listen-through-setup"
    return app.response_class(
        json.dumps(data),
        mimetype="application/json",
        headers={"Content-Disposition": f"attachment; filename={name}-{data['exported_at'][:10]}.json"},
    )


@app.route("/listen-through/restore", methods=["POST"])
def listen_through_restore():
    back = redirect(url_for("listen_through_page") + "#move")
    if listen_run_module.load() is not None:
        flash("A listen-through is under way here - end it before importing over it.")
        return back
    if "confirm" not in request.form:
        flash("Tick the box to confirm replacing this copy's setup.")
        return back
    upload = request.files.get("setup")
    if upload is None or not upload.filename:
        flash("Choose the exported file first.")
        return back
    try:
        data = listen_transfer_module.parse(upload.read())
    except ValueError as exc:
        flash(f"Couldn't import: {exc}")
        return back
    c = listen_transfer_module.restore(data)
    message = (
        f"Imported {c['playlists']} playlists{' and Liked Songs' if c['liked'] else ''}, "
        f"{c['artists']} filtered artists with {c['picks']} ticks, {c['swaps']} local file suggestions "
        f"and {c['pairs']:,} transition suggestions ({c['links']:,} answered)."
    )
    if c["run"]:
        session.pop("listen_setup", None)
        listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True), min_age_seconds=0)
        flash(
            f"{message} Your listen-through is back too ({len(c['run']['songs']):,} songs, started "
            f"{_ago(c['run']['started_at'])}); your progress comes from your scrobbles, and up next is being "
            "updated. Build the song list before changing it."
        )
    else:
        flash(f"{message} Build the song list to read them.")
    return redirect(url_for("listen_through_page"))


# --- Listen Through: local files ------------------------------------------------


def _listen_ready():
    """(pool, state) once there's a song list to work on, else None."""
    pool = listen_songs_module.load_pool()
    return (pool, listen_store_module.load()) if pool else None


def _start_listen_job(target, heading: str, description: str):
    return _start_job(
        _listen_job,
        target,
        status_url=url_for("listen_through_job_status"),
        cancel_url=url_for("listen_through_job_cancel"),
        result_url=url_for("listen_through_job_result"),
        back_url=url_for("listen_through_page"),
        heading=heading,
        description=description,
    )


def _short_id(uri: str) -> str:
    return hashlib.sha1(uri.encode()).hexdigest()[:12]


@app.route("/listen-through/swaps/find")
def listen_through_swaps_find():
    ready = _listen_ready()
    if not ready or not _lastfm_configured() or get_authenticated_client() is None:
        return redirect(url_for("listen_through_page"))
    pool, _ = ready
    local_files = [t for t in pool["tracks"] if t["is_local"]]

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = listen_swaps_module.find_proposals(sp, local_files, cancel_check)
        return {"message": (
            f"Looked up {result['searched']} local file{'s' if result['searched'] != 1 else ''}: "
            f"{result['matched']} with a Spotify version to review, {result['unmatched']} with none found."
        )}

    return _start_listen_job(
        target,
        "Looking for Spotify versions…",
        "Searching Spotify for each local file. This takes a few minutes. Results are saved as it goes, so it's safe to cancel. "
        "Nothing is swapped until you approve it.",
    )


SWAP_FILTERS = {
    "undecided": "To review",
    "approved": "Approved",
    "skipped": "Left out",
    "unmatched": "No match found",
    "all": "All",
}
SWAPS_PER_PAGE = 25


@app.route("/listen-through/swaps")
def listen_through_swaps():
    ready = _listen_ready()
    if not ready:
        return redirect(url_for("listen_through_page"))
    pool, state = ready
    view = listen_listing_module.current(pool, state)["view"]
    saved = listen_swaps_module.load()
    # Local files whose swap is approved have left the list's "local" bucket,
    # so go by the pool, not the view.
    local_files = [t for t in pool["tracks"] if t["is_local"]]

    show = request.args.get("show", "undecided")
    if show not in SWAP_FILTERS:
        show = "undecided"
    query = request.args.get("q", "").strip().casefold()
    rows = []
    for track in local_files:
        entry = saved.get(track["uri"])
        if entry is None:
            continue
        if show == "undecided" and not (entry["candidates"] and entry["decision"] is None):
            continue
        if show == "approved" and entry["decision"] != "approved":
            continue
        if show == "skipped" and entry["decision"] != "skipped":
            continue
        if show == "unmatched" and entry["candidates"]:
            continue
        if query and query not in f"{track['artists']} {track['name']} {track['album']}".casefold():
            continue
        rows.append({"id": _short_id(track["uri"]), "local": track, **entry})
    rows.sort(key=lambda r: _listen_sort_key(r["local"]))

    pages = max(1, -(-len(rows) // SWAPS_PER_PAGE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    start = (page - 1) * SWAPS_PER_PAGE
    return render_template(
        "listen_through_swaps.html",
        rows=rows[start : start + SWAPS_PER_PAGE],
        total=len(rows),
        page=page,
        pages=pages,
        show=show,
        filters=SWAP_FILTERS,
        q=request.args.get("q", "").strip(),
        summary=listen_swaps_module.summary([t["uri"] for t in local_files]),
        looked_up_all=all(t["uri"] in saved for t in local_files),
        counts=view["counts"],
    )


@app.route("/listen-through/swaps/decide", methods=["POST"])
def listen_through_swaps_decide():
    saved = listen_swaps_module.load()
    by_id = {_short_id(uri): uri for uri in saved}
    decisions: dict[str, str | None] = {}
    for short_id in request.form.getlist("shown"):
        uri = by_id.get(short_id)
        if uri is None:
            continue
        choice = request.form.get(f"choice:{short_id}", "")
        entry = saved[uri]
        if request.form.get("bulk") == "close" and not choice and entry["candidates"] and entry["candidates"][0].get("close"):
            choice = entry["candidates"][0]["uri"]
        decisions[uri] = choice or None
    changed = listen_swaps_module.decide(decisions)
    flash(f"Saved {changed} change{'s' if changed != 1 else ''}.")
    return redirect(request.form.get("next") or url_for("listen_through_swaps"))


# --- Listen Through: transitions -------------------------------------------------------


@app.route("/listen-through/transitions/find")
def listen_through_transitions_find():
    ready = _listen_ready()
    if not ready or not _lastfm_configured() or get_authenticated_client() is None:
        return redirect(url_for("listen_through_page"))
    pool, state = ready
    songs = listen_listing_module.current(pool, state)["view"]["songs"]

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = listen_transitions_module.find_pairs(sp, songs, cancel_check)
        return {"message": (
            f"Suggested {result['both'] + result['missing']:,} transitions: {result['both']:,} between two songs "
            f"already in the list and {result['missing']:,} that would add a song."
        )}

    return _start_listen_job(
        target,
        "Finding transitions…",
        "Finding neighbouring album songs and how often you've played them back to back.",
    )


TRANSITION_STATUSES = {"undecided": "To review", "join": "Joined", "split": "Not joined", "all": "All"}
TRANSITION_EVIDENCE = {"played": "Played back to back", "all": "Every neighbouring pair"}
ALBUMS_PER_PAGE = 20


@app.route("/listen-through/transitions")
def listen_through_transitions():
    ready = _listen_ready()
    if not ready:
        return redirect(url_for("listen_through_page"))
    pool, state = ready
    current = listen_listing_module.current(pool, state)

    status = request.args.get("status", "undecided")
    status = status if status in TRANSITION_STATUSES else "undecided"
    evidence = request.args.get("evidence", "played")
    evidence = evidence if evidence in TRANSITION_EVIDENCE else "played"
    query = request.args.get("q", "").strip().casefold()
    added_uris = {t["uri"] for t in state["added"]}

    albums: dict[str, dict] = {}
    for pair in current["pairs"]:
        by_hand = pair["a"]["uri"] in added_uris or pair["b"]["uri"] in added_uris
        if evidence == "played" and not pair["together"] and not by_hand:
            continue
        if status == "undecided" and pair["answer"] is not None:
            continue
        if status in ("join", "split") and pair["answer"] != status:
            continue
        if query and query not in f"{pair['a']['artists']} {pair['album']} {pair['a']['name']} {pair['b']['name']}".casefold():
            continue
        group = albums.setdefault(
            pair["a"]["album_id"], {"album": pair["album"], "artists": pair["a"]["artists"], "pairs": [], "best": 0}
        )
        group["pairs"].append(pair)
        group["best"] = max(group["best"], pair["together"])
    groups = sorted(albums.values(), key=lambda g: (-g["best"], g["artists"].casefold(), g["album"].casefold()))
    for group in groups:
        group["pairs"].sort(key=lambda p: p["a"].get("track_number") or 0)

    pages = max(1, -(-len(groups) // ALBUMS_PER_PAGE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    start = (page - 1) * ALBUMS_PER_PAGE
    return render_template(
        "listen_through_transitions.html",
        groups=groups[start : start + ALBUMS_PER_PAGE],
        total_pairs=sum(len(g["pairs"]) for g in groups),
        total_albums=len(groups),
        page=page,
        pages=pages,
        status=status,
        evidence=evidence,
        statuses=TRANSITION_STATUSES,
        evidences=TRANSITION_EVIDENCE,
        q=request.args.get("q", "").strip(),
        added=state["added"],
        added_uris=added_uris,
        summary=listen_transitions_module.summary(current["pairs"], current["chains"]),
        pairs_built=listen_transitions_module.load() is not None,
    )


@app.route("/listen-through/transitions/answer", methods=["POST"])
def listen_through_transitions_answer():
    answers: dict[str, str | None] = {}
    for pid in request.form.getlist("shown"):
        answer = request.form.get(f"answer:{pid}", "")
        answers[pid] = answer if answer in (listen_transitions_module.JOIN, listen_transitions_module.SPLIT) else None
    listen_store_module.set_links(answers)
    flash("Saved.")
    return redirect(request.form.get("next") or url_for("listen_through_transitions"))


_SPOTIFY_TRACK_ID = re.compile(r"track[/:]([A-Za-z0-9]{22})(?![A-Za-z0-9])|^([A-Za-z0-9]{22})$")


@app.route("/listen-through/transitions/add", methods=["POST"])
def listen_through_transitions_add():
    back = redirect(url_for("listen_through_transitions") + "#add-song")
    ready = _listen_ready()
    sp = get_authenticated_client()
    if not ready:
        return redirect(url_for("listen_through_page"))
    if sp is None:
        return redirect(url_for("login"))
    pool, state = ready
    match = _SPOTIFY_TRACK_ID.search(request.form.get("link", "").strip())
    if match is None:
        flash("Paste a Spotify song link (Share → Copy Song Link in Spotify).")
        return back
    try:
        raw = sp.track(match.group(1) or match.group(2))
    except SpotifyException:
        flash("Spotify couldn't find that song.")
        return back
    track = listen_songs_module.compact(playlist_cache_module.track_dict(raw, None))
    track["plays"] = listen_songs_module.plays_for(track, listen_songs_module.plays_index())
    label = f"{track['name']} by {track['artists']}"

    songs = listen_listing_module.current(pool, state)["view"]["songs"]
    in_list = any(t["uri"] == track["uri"] for t in songs)
    def where_is(t: dict) -> str:
        return f"track {t['track_number']} of {t['album']}" if t.get("track_number") else t["album"]

    replaced = used_listed = None
    if not in_list:
        # The same song from another release is in the list. Use whichever
        # release sits with the rest of its album in the list: the pasted
        # one (it then replaces the other) or else the one already there.
        key = listen_songs_module.song_key(track)
        other = next((t for t in songs if listen_songs_module.song_key(t) == key), None)
        if other is not None:
            fits = bool(listen_transitions_module.neighbours(track, songs))
            other_fits = bool(listen_transitions_module.neighbours(other, songs))
            if fits and not other_fits:
                replaced = other
            else:
                used_listed, track, in_list = track, dict(other), True
                label = f"{track['name']} by {track['artists']}"
    album_view = redirect(url_for("listen_through_transitions", status="all", evidence="all", q=track["album"]))
    if in_list and replaced is None and track["uri"] in {t["uri"] for t in state["added"]}:
        flash(f"{label} is already added - its pairs are below.")
        return album_view

    # A song already in the list is kept here too, so its pairs show in its
    # album even when they haven't been played back to back.
    pairs = listen_transitions_module.neighbours(track, songs)
    listen_store_module.add_song(track, replaces=replaced["uri"] if replaced else None)
    where = where_is(track)

    def release(t: dict, versus: dict) -> str:
        if t["album"].casefold() == versus["album"].casefold():
            total = f"{t['album_total_tracks']}-track " if t.get("album_total_tracks") else ""
            return f"the {total}release of {t['album']}"
        return t["album"]

    if replaced is not None:
        done = (
            f"Added {label} from {release(track, replaced)} (track {track['track_number']}) in place of "
            f"the copy from {release(replaced, track)}, so it sits with the rest of its album."
        )
    elif used_listed is not None:
        done = f"Your list already has {label} from {release(track, used_listed)}, so that version is used."
    elif in_list:
        done = f"{label} ({where}) was already in the song list."
    else:
        done = f"Added {label} ({where})."
    if pairs:
        others = [p["a"] if p["b"]["uri"] == track["uri"] else p["b"] for p in pairs]
        joined = " and ".join(f"{t['track_number']}. {t['name']}" for t in others)
        flash(f"{done} Its pairs with {joined} are below - join them or not.")
    else:
        flash(f"{done} Neither song next to it on that album is in the list, so there's nothing to join it to.")
    return album_view


@app.route("/api/listen-through/search")
def api_listen_through_search():
    """Spotify songs matching what's typed (or the one song a pasted link
    is), each marked "in" if it's already in the song list - or, with
    for=run, in the listen-through under way."""
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401
    typed = request.args.get("q", "").strip()
    if len(typed) < 2:
        return jsonify({"results": []})
    match = _SPOTIFY_TRACK_ID.search(typed)
    try:
        if match is not None:
            items = [sp.track(match.group(1) or match.group(2))]
        else:
            items = sp.search(typed, type="track", limit=10)["tracks"]["items"]
    except SpotifyException:
        return jsonify({"results": [], "error": "Spotify couldn't search just now."})
    tracks = [listen_songs_module.compact(playlist_cache_module.track_dict(item, None)) for item in items if item]

    if request.args.get("for") == "run":
        run = listen_run_module.load() or {"songs": []}
        keys = {key for song in run["songs"] for key in listen_run_module._keys(song)}
        uris = {song["uri"] for song in run["songs"]}
        is_in = lambda t: t["uri"] in uris or bool(keys & set(listen_run_module._keys(t)))
    else:
        ready = _listen_ready()
        songs = listen_listing_module.current(*ready)["view"]["songs"] if ready else []
        uris = {song["uri"] for song in songs}
        is_in = lambda t: t["uri"] in uris
    return jsonify(
        {
            "results": [
                {
                    "uri": t["uri"],
                    "name": t["name"],
                    "artists": t["artists"],
                    "album": t["album"],
                    "year": t.get("release_year"),
                    "track_number": t.get("track_number"),
                    "in": is_in(t),
                }
                for t in tracks
            ]
        }
    )


@app.route("/listen-through/run/add", methods=["POST"])
def listen_through_run_add():
    back = redirect(url_for("listen_through_page") + "#add-song")
    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))
    match = _SPOTIFY_TRACK_ID.search(request.form.get("link", "").strip())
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
        return redirect(url_for("listen_through_page"))
    listen_store_module.add_song(track)  # so changing the song list later keeps it
    ahead = result["ahead"]
    if ahead < listen_run_module.UP_NEXT_SIZE:
        # Into up next now, rather than at the next hourly update.
        listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True), min_age_seconds=0)
        flash(f"Added {label}, {ahead:,} song{'s' if ahead != 1 else ''} from where you are - it's going into up next.")
    else:
        flash(f"Added {label}, {ahead:,} songs from where you are.")
    return back


@app.route("/listen-through/transitions/remove-added", methods=["POST"])
def listen_through_transitions_remove_added():
    uri = request.form.get("uri", "")
    state = listen_store_module.load()
    added = next((t for t in state["added"] if t["uri"] == uri), None)
    pool = listen_songs_module.load_pool()
    if added is not None and pool is not None:
        without = {**state, "added": [t for t in state["added"] if t["uri"] != uri]}
        remaining = listen_listing_module.current(pool, without)["view"]["songs"]
        stays = any(t["uri"] == uri for t in remaining)
        key = listen_songs_module.song_key(added)
        other = None if stays else next((t for t in remaining if listen_songs_module.song_key(t) == key), None)
        listen_store_module.remove_song(uri, clear_links=not stays)
        if stays:
            flash(f"{added['name']} by {added['artists']} is in your chosen playlists, so it stays in the list.")
        elif other is not None:
            total = f"{other['album_total_tracks']}-track " if other.get("album_total_tracks") else ""
            album = f"the {total}release of {other['album']}" if other["album"].casefold() == added["album"].casefold() else other["album"]
            flash(f"{added['name']} by {added['artists']} is back to the copy from {album}.")
        else:
            flash(f"Took {added['name']} by {added['artists']} back out of the list.")
    return redirect(url_for("listen_through_transitions") + "#add-song")


@app.route("/listen-through/play", methods=["POST"])
def listen_through_play():
    """Plays the end of one song running into the next, on the Spotify device
    that's active, to hear whether the join works. Needs Spotify Premium."""
    ready = _listen_ready()
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"ok": False, "message": "Log in with Spotify again."}), 401
    pair_id = request.form.get("pair", "")
    pair = next((p for p in (listen_listing_module.current(*ready)["pairs"] if ready else []) if p["id"] == pair_id), None)
    if pair is None:
        return jsonify({"ok": False, "message": "That pair isn't in the list any more."}), 404
    lead_in_ms = 12_000
    try:
        sp.start_playback(
            uris=[pair["a"]["uri"], pair["b"]["uri"]],
            position_ms=max(0, (pair["a"].get("duration_ms") or 0) - lead_in_ms),
        )
    except SpotifyException as exc:
        message = now_playing_module.playback_error(exc)
        return jsonify({"ok": False, "message": message}), 400
    return jsonify({"ok": True, "message": f"Playing the end of {pair['a']['name']} into {pair['b']['name']}."})


# --- Listen Through: the listen-through itself ------------------------------------------


def _ago(seconds: int | None) -> str:
    if not seconds:
        return ""
    gone = max(0, int(time.time()) - seconds)
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if gone >= size:
            count = gone // size
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"


def _listen_run_page(run: dict):
    # Opening the page brings up next up to date (in the background, so the
    # page doesn't wait on Spotify; it reloads itself when that finishes).
    started_update = listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True))
    state = listen_run_module.progress(run)
    songs = run["songs"]
    last = songs[state["last"]] if state["last"] is not None else None
    up_next = [songs[i] for i in state["up_next"][:8]]
    counts = state["counts"]
    return render_template(
        "listen_through_run.html",
        run=run,
        counts=counts,
        done_share=(counts["heard"] + counts["skipped"] + counts["unavailable"]) / counts["total"] if counts["total"] else 0,
        last=last,
        last_ago=_ago(state["last_at"]),
        up_next=up_next,
        up_next_total=len(state["up_next"]),
        started_ago=_ago(run["started_at"]),
        updated_ago=_ago(run.get("updated_at")),
        updating=started_update or listen_run_module.is_updating(),
    )


@app.route("/api/listen-through/updating")
def api_listen_through_updating():
    return jsonify({"updating": listen_run_module.is_updating()})


@app.route("/listen-through/start", methods=["POST"])
def listen_through_start():
    ready = _listen_ready()
    if not ready or listen_run_module.load() is not None or get_authenticated_client() is None:
        return redirect(url_for("listen_through_page"))
    if "confirm" not in request.form:
        flash("Tick the box to confirm the song list is final, then start.")
        return redirect(url_for("listen_through_page") + "#start")
    current = listen_listing_module.current(*ready)
    songs, chains = current["view"]["songs"], current["chains"]

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        run = listen_run_module.start(sp, songs, chains)
        return {"message": (
            f"Started: {len(run['songs']):,} songs shuffled, and the first ones are in your "
            f"\"{run['playlist_name']}\" playlist."
        )}

    return _start_listen_job(
        target,
        "Starting your listen-through…",
        "Shuffling the song list with each artist's songs spread apart, then making the up next playlist.",
    )


@app.route("/listen-through/apply", methods=["POST"])
def listen_through_apply():
    """Applies the changed song list to the listen-through under way: what's
    been heard or skipped stays, everything still to come is reshuffled
    from the list as it is now."""
    ready = _listen_ready()
    if not ready or listen_run_module.load() is None:
        return redirect(url_for("listen_through_page"))
    if "confirm" not in request.form:
        flash("Tick the box to confirm, then apply the changes.")
        return redirect(url_for("listen_through_page") + "#start")
    current = listen_listing_module.current(*ready)
    result = listen_run_module.rebuild(current["view"]["songs"], current["chains"])
    session.pop("listen_setup", None)
    if result is None:
        return redirect(url_for("listen_through_page"))
    listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True), min_age_seconds=0)
    flash(
        f"Changes applied. Your {result['heard']:,} heard and {result['skipped']:,} skipped songs are kept; "
        f"the {result['to_come']:,} songs still to come are reshuffled ({result['new']:,} new, "
        f"{result['gone']:,} taken out). Up next is being updated."
    )
    return redirect(url_for("listen_through_page"))


@app.route("/listen-through/skipped")
def listen_through_skipped():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through_page"))
    state = listen_run_module.progress(run)
    rows = [{**run["songs"][i], "position": i + 1} for i in state["skipped"]]
    pages = max(1, -(-len(rows) // LISTEN_PAGE_SIZE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    start = (page - 1) * LISTEN_PAGE_SIZE
    return render_template(
        "listen_through_skipped.html",
        rows=rows[start : start + LISTEN_PAGE_SIZE],
        total=len(rows),
        page=page,
        pages=pages,
        put_back=len(run["put_back"]),
        marked_played=len(run.get("marked_played", {})),
        unavailable=[{**run["songs"][i], "position": i + 1} for i in state["unavailable"]],
    )


# The views of how a listen-through is going. Each is a page of rows, 100 at a time.
LISTEN_STATUSES = (
    ("all", "All"),
    ("heard", "Heard"),
    ("skipped", "Skipped"),
    ("unavailable", "Unavailable"),
    ("left", "Left"),
)
LISTEN_ORDER_KINDS = (
    ("ahead", "Played ahead"),
    ("back", "Went back"),
    ("again", "Played again"),
)


def _listen_page_of(rows: list, page: int | None) -> dict:
    pages = max(1, -(-len(rows) // LISTEN_PAGE_SIZE))
    page = min(max(1, page or 1), pages)
    start = (page - 1) * LISTEN_PAGE_SIZE
    return {"rows": rows[start : start + LISTEN_PAGE_SIZE], "total": len(rows), "page": page, "pages": pages}


def _listen_when(timestamp: int) -> dict:
    return {
        "when": _ago(timestamp),
        "when_title": datetime.fromtimestamp(timestamp, timezone.utc).strftime("%d %b %Y %H:%M UTC"),
    }


def _listen_date(timestamp: int | None) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%d %b %Y") if timestamp else ""


def _listen_view(view: str, **context):
    return render_template("listen_through_view.html", view=view, **context)


@app.route("/listen-through/songs")
def listen_through_songs():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through_page"))
    state = listen_run_module.progress(run)
    songs = run["songs"]
    status = request.args.get("status", "all")
    if status not in dict(LISTEN_STATUSES):
        status = "all"
    query = request.args.get("q", "").strip()
    skipped, unavailable = set(state["skipped"]), set(state["unavailable"])
    up_next = set(state["up_next"])
    rows = []
    for i, song in enumerate(songs):
        heard_at = state["heard"].get(song["uri"])
        if heard_at:
            kind = "heard"
        elif i in skipped:
            kind = "skipped"
        elif i in unavailable:
            kind = "unavailable"
        else:
            kind = "left"
        if status != "all" and kind != status:
            continue
        if query and query.casefold() not in f"{song['artists']} {song['name']} {song['album']}".casefold():
            continue
        rows.append(
            {
                **song,
                "position": i + 1,
                "status": kind,
                "in_up_next": i in up_next,
                "heard_at": heard_at or 0,
                **(_listen_when(heard_at) if heard_at else {}),
            }
        )
    if status == "heard":
        rows.sort(key=lambda row: -row["heard_at"])
    shown = _listen_page_of(rows, request.args.get("page", 1, type=int))
    first_scrobbled = listen_run_module.first_scrobbled(shown["rows"])  # only the page's songs: matching is slow
    for row in shown["rows"]:
        row["first_scrobbled"] = _listen_date(first_scrobbled.get(row["uri"]))
    return _listen_view(
        "songs",
        counts=state["counts"],
        statuses=LISTEN_STATUSES,
        status=status,
        q=query,
        **shown,
    )


@app.route("/listen-through/order")
def listen_through_order():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through_page"))
    _, events = listen_run_module.activity(run)
    songs = run["songs"]
    kind = request.args.get("kind", "ahead")
    if kind not in dict(LISTEN_ORDER_KINDS):
        kind = "ahead"
    totals = {k: 0 for k, _ in LISTEN_ORDER_KINDS}
    rows = []
    for event in events["order"]:
        k = event["kind"]
        if k == "ahead" and event["ahead"] < listen_run_module.JUMP_MIN:
            continue  # in the order, give or take a few songs passed over
        totals[k] += 1
        if k == kind:
            rows.append({**songs[event["index"]], "position": event["index"] + 1, **event, **_listen_when(event["timestamp"])})
    rows.sort(key=lambda row: -row["timestamp"])
    return _listen_view(
        "order",
        kinds=LISTEN_ORDER_KINDS,
        kind=kind,
        totals=totals,
        jump_min=listen_run_module.JUMP_MIN,
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


@app.route("/listen-through/outside")
def listen_through_outside():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through_page"))
    _, events = listen_run_module.activity(run)
    query = request.args.get("q", "").strip().casefold()
    by_title: dict[str, dict] = {}
    for song in run["songs"]:
        by_title.setdefault(listen_run_module._key("", song["name"])[1], song)
    grouped: dict[tuple[str, str], dict] = {}
    for scrobble in events["outside"]:
        key = listen_run_module._key(scrobble["artist"], scrobble["name"])
        row = grouped.setdefault(key, {"artist": scrobble["artist"], "name": scrobble["name"], "plays": 0, "timestamp": 0})
        row["plays"] += 1
        if scrobble["timestamp"] >= row["timestamp"]:
            row.update(timestamp=scrobble["timestamp"], artist=scrobble["artist"], name=scrobble["name"])
    rows = []
    for key, row in grouped.items():
        if query and query not in f"{row['artist']} {row['name']}".casefold():
            continue
        # The same title in the list under another artist: a likely spelling difference.
        close = by_title.get(listen_run_module._key("", row["name"])[1])
        rows.append({**row, "close": close, **_listen_when(row["timestamp"])})
    rows.sort(key=lambda row: -row["timestamp"])
    return _listen_view(
        "outside",
        q=query,
        plays=sum(row["plays"] for row in rows),
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


@app.route("/listen-through/artists")
def listen_through_artists():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through_page"))
    state = listen_run_module.progress(run)
    skipped, unavailable = set(state["skipped"]), set(state["unavailable"])
    query = request.args.get("q", "").strip().casefold()
    sort = request.args.get("sort", "left")
    if sort not in ("left", "heard", "total", "name"):
        sort = "left"
    groups: dict[str, dict] = {}
    for i, song in enumerate(run["songs"]):
        names = song.get("artist_names") or [song.get("artists") or ""]
        group = groups.setdefault(
            listen_run_module._fold(names[0]),
            {"name": names[0], "total": 0, "heard": 0, "skipped": 0, "unavailable": 0, "left": 0},
        )
        group["total"] += 1
        if song["uri"] in state["heard"]:
            group["heard"] += 1
        elif i in skipped:
            group["skipped"] += 1
        elif i in unavailable:
            group["unavailable"] += 1
        else:
            group["left"] += 1
    rows = [g for g in groups.values() if not query or query in g["name"].casefold()]
    rows.sort(key=lambda g: g["name"].casefold() if sort == "name" else (-g[sort], g["name"].casefold()))
    return _listen_view(
        "artists",
        q=query,
        sort=sort,
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


LISTEN_PLAY_GROUPS = (
    ("all", "All"),
    ("in", "In order"),
    ("out", "Out of order"),
    ("outside", "Outside the list"),
)


@app.route("/listen-through/recent")
def listen_through_recent():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through_page"))
    _, events = listen_run_module.activity(run)
    plays = listen_views_module.plays(run, events)
    group = request.args.get("group", "all")
    if group not in dict(LISTEN_PLAY_GROUPS):
        group = "all"
    totals = {key: sum(1 for p in plays if key == "all" or p["group"] == key) for key, _ in LISTEN_PLAY_GROUPS}
    rows = [{**p, **_listen_when(p["timestamp"])} for p in plays if group == "all" or p["group"] == group]
    return _listen_view(
        "recent",
        groups=LISTEN_PLAY_GROUPS,
        group=group,
        totals=totals,
        jump_min=listen_run_module.JUMP_MIN,
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


@app.route("/listen-through/days")
def listen_through_days():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through_page"))
    _, events = listen_run_module.activity(run)
    return _listen_view(
        "days",
        plays=listen_views_module.days(events),
        started_at=run["started_at"],
    )


@app.route("/listen-through/albums")
def listen_through_albums():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through_page"))
    state = listen_run_module.progress(run)
    pool = listen_songs_module.load_pool()
    album_ids = {t["uri"]: t["album_id"] for t in pool["tracks"] if t.get("album_id")} if pool else {}
    everything = listen_views_module.albums(run, state, album_ids)
    finished = request.args.get("show") == "finished"
    sort = request.args.get("sort", "highest")
    if sort not in listen_views_module.ALBUM_SORTS:
        sort = "highest"
    query = request.args.get("q", "").strip()
    totals = {
        "progress": sum(1 for a in everything if a["share"] < 1),
        "finished": sum(1 for a in everything if a["share"] >= 1),
    }
    rows = [
        a
        for a in everything
        if (a["share"] >= 1) == finished and (not query or query.casefold() in f"{a['name']} {a['artist']}".casefold())
    ]
    rows.sort(key=listen_views_module.ALBUM_SORTS[sort][1])
    return _listen_view(
        "albums",
        sorts=[(key, label) for key, (label, _) in listen_views_module.ALBUM_SORTS.items()],
        sort=sort,
        finished=finished,
        totals=totals,
        q=query,
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


@app.route("/listen-through/put-back", methods=["POST"])
def listen_through_put_back():
    uris = request.form.getlist("uri")
    if uris:
        listen_run_module.put_back(uris)
        # Straight into up next, rather than at the next hourly update.
        listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True), min_age_seconds=0)
        flash(f"Put back {len(uris)} song{'s' if len(uris) != 1 else ''}. They're at the front of up next.")
    return redirect(request.form.get("next") or url_for("listen_through_skipped"))


@app.route("/listen-through/mark-played", methods=["POST"])
def listen_through_mark_played():
    uris = request.form.getlist("uri")
    if uris:
        count = listen_run_module.mark_played(uris)
        flash(f"Marked {count} song{'s' if count != 1 else ''} as played.")
    return redirect(request.form.get("next") or url_for("listen_through_skipped"))


@app.route("/listen-through/end", methods=["POST"])
def listen_through_end():
    if request.form.get("confirm", "").strip().lower() != "end":
        flash("Type END to confirm.")
        return redirect(url_for("listen_through_page") + "#end")
    listen_run_module.end()
    flash("Ended the listen-through. The up next playlist was left as it is.")
    return redirect(url_for("listen_through_page"))


LISTEN_LISTS = {
    "songs": ("Songs in the list", "songs", "What the shuffle will draw from, one version of each song."),
    "duplicates": (
        "Duplicates removed",
        "duplicates",
        "The same song on more than one release. The album version is kept; the others are left out.",
    ),
    "held_back": (
        "Held back by the artist filter",
        "held_back",
        "Songs by a filtered artist that aren't ticked.",
    ),
    "local": (
        "Local files",
        "local",
        "Local files can't be added to a Spotify playlist. Swapping each for its Spotify version comes next; until then they aren't in the list.",
    ),
}


def _listen_sort_key(track: dict):
    artists = (track.get("artists") or "").casefold()
    if artists.startswith("the "):
        artists = artists[4:]
    return (artists, (track.get("album") or "").casefold(), track.get("disc_number") or 0, track.get("track_number") or 0)


@app.route("/listen-through/list/<kind>")
def listen_through_list(kind: str):
    pool = listen_songs_module.load_pool()
    if kind not in LISTEN_LISTS or pool is None:
        return redirect(url_for("listen_through_page"))
    title, key, blurb = LISTEN_LISTS[kind]
    songs = listen_listing_module.current(pool, listen_store_module.load())["view"]

    query = request.args.get("q", "").strip().casefold()

    def matches(track: dict) -> bool:
        return query in f"{track['artists']} {track['name']} {track['album']}".casefold()

    if kind == "duplicates":
        rows = [d for d in songs["duplicates"] if not query or any(matches(t) for t in [d["kept"], *d["dropped"]])]
        rows.sort(key=lambda d: _listen_sort_key(d["kept"]))
    else:
        rows = sorted((t for t in songs[key] if not query or matches(t)), key=_listen_sort_key)

    pages = max(1, -(-len(rows) // LISTEN_PAGE_SIZE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    start = (page - 1) * LISTEN_PAGE_SIZE
    return render_template(
        "listen_through_list.html",
        kind=kind,
        title=title,
        blurb=blurb,
        rows=rows[start : start + LISTEN_PAGE_SIZE],
        total=len(rows),
        page=page,
        pages=pages,
        q=request.args.get("q", "").strip(),
        source_names=[s["name"] for s in pool["sources"]],
    )


# --- Most Played -----------------------------------------------------------
# Your most-scrobbled tracks, artists, or albums from Last.fm, enriched with
# Spotify metadata (release date, genre, popularity) for filtering. Artists
# and Albums mode are read-only browsing; only Tracks mode can add results
# to a playlist.


@app.route("/most-played")
def most_played_picker():
    if not _credentials_configured():
        return render_template("most_played.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "most_played.html",
        needs_credentials=False,
        needs_lastfm=not _lastfm_configured(),
        logged_in=sp is not None,
        field_operators=most_played_module.FIELD_OPERATORS,
        periods=lastfm_client_module.PERIODS,
    )


@app.route("/most-played/scan")
def most_played_scan():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    entity_type = request.args.get("entity_type")
    period = request.args.get("period", "overall")
    count = request.args.get("count", type=int)
    fields = request.args.getlist("field")
    operators = request.args.getlist("operator")
    values = request.args.getlist("value")
    value2s = request.args.getlist("value2")

    if (
        entity_type not in most_played_module.FIELD_OPERATORS
        or period not in lastfm_client_module.PERIODS
        or not count
        or len(fields) != len(operators)
        or len(fields) != len(values)
        or len(fields) != len(value2s)
        or any(not v for v in values)
    ):
        return redirect(url_for("most_played_picker"))

    count = max(1, min(count, 200))
    criteria = [
        {"field": f, "operator": o, "value": v, "value2": v2 or None}
        for f, o, v, v2 in zip(fields, operators, values, value2s)
    ]

    return _start_job(
        _most_played_job,
        _run_most_played_scan(entity_type, period, count, criteria),
        status_url=url_for("most_played_scan_status"),
        cancel_url=url_for("most_played_scan_cancel"),
        result_url=url_for("most_played_scan_result"),
        back_url=url_for("most_played_picker"),
        heading="Looking up your most played…",
        description="Reading Last.fm and matching songs on Spotify. Conditions on First Played or Last Played need your full listening history. " + HISTORY_NOTE,
    )


@app.route("/most-played/scan/status")
def most_played_scan_status():
    return jsonify(_most_played_job.status())


@app.route("/most-played/scan/cancel", methods=["POST"])
def most_played_scan_cancel():
    _most_played_job.cancel()
    return jsonify({"ok": True})


@app.route("/most-played/scan/result")
def most_played_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _most_played_job.result
    if result is None:
        return redirect(url_for("most_played_picker"))

    return render_template(
        "most_played_result.html",
        entity_type=result["entity_type"],
        results=result["results"],
        unresolved_count=result["unresolved_count"],
        count=result["count"],
        scanned_count=result["scanned_count"],
        truncated=result["truncated"],
    )


@app.route("/most-played/apply", methods=["POST"])
def most_played_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _most_played_job.result
    if result is None or result["entity_type"] != "track":
        return redirect(url_for("most_played_picker"))

    result_uris = {t["uri"] for t in result["results"]}
    selected_uris = [uri for uri in request.form.getlist("track") if uri in result_uris]
    if not selected_uris:
        return redirect(url_for("most_played_scan_result"))

    destination_mode = request.form.get("destination_mode")
    if destination_mode == "new":
        destination_name = request.form.get("destination_name", "").strip()
        if not destination_name:
            return redirect(url_for("most_played_scan_result"))
        playlist_id = playlist_filter_module.create_playlist(sp, destination_name)
        playlist_name = destination_name
    else:
        playlist_id = request.form.get("destination_playlist_id")
        playlist_name = request.form.get("destination_playlist_name")
        if not playlist_id:
            return redirect(url_for("most_played_scan_result"))

    added, skipped, local_skipped = playlist_filter_module.add_tracks_to_playlist(
        sp, playlist_id, selected_uris
    )
    _most_played_job.result = None

    return render_template(
        "most_played_done.html",
        added=added,
        skipped=skipped,
        local_skipped=local_skipped,
        playlist_id=playlist_id,
        playlist_name=playlist_name,
    )


# --- Forgotten Favourites --------------------------------------------------
# Tracks with a lot of all-time scrobbles that haven't been played in a
# while, so they can be rediscovered. Separate from Most Played so its form
# is just the two questions that matter here; manual only, not a Cascade
# step.


@app.route("/forgotten-favourites")
def forgotten_favourites_picker():
    if not _credentials_configured():
        return render_template("forgotten_favourites.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "forgotten_favourites.html",
        needs_credentials=False,
        needs_lastfm=not _lastfm_configured(),
        logged_in=sp is not None,
    )


@app.route("/forgotten-favourites/scan")
def forgotten_favourites_scan():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    min_plays = request.args.get("min_plays", type=int)
    months = request.args.get("months", type=int)
    if not min_plays or not months or min_plays < 1 or months < 1:
        return redirect(url_for("forgotten_favourites_picker"))

    return _start_job(
        _forgotten_job,
        _run_forgotten_favourites_scan(min_plays, months),
        status_url=url_for("forgotten_favourites_scan_status"),
        cancel_url=url_for("forgotten_favourites_scan_cancel"),
        result_url=url_for("forgotten_favourites_scan_result"),
        back_url=url_for("forgotten_favourites_picker"),
        heading="Looking for forgotten favourites…",
        description="Reading Last.fm, matching songs on Spotify and checking your library. " + HISTORY_NOTE,
    )


@app.route("/forgotten-favourites/scan/status")
def forgotten_favourites_scan_status():
    return jsonify(_forgotten_job.status())


@app.route("/forgotten-favourites/scan/cancel", methods=["POST"])
def forgotten_favourites_scan_cancel():
    _forgotten_job.cancel()
    return jsonify({"ok": True})


@app.route("/forgotten-favourites/scan/result")
def forgotten_favourites_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _forgotten_job.result
    if result is None:
        return redirect(url_for("forgotten_favourites_picker"))

    return render_template(
        "forgotten_favourites_result.html",
        results=result["results"],
        unmatched=result["unmatched"],
        no_history_count=result["no_history_count"],
        truncated=result["truncated"],
        max_results=forgotten_favourites_module.MAX_RESULTS,
        min_plays=result["min_plays"],
        months=result["months"],
    )


@app.route("/forgotten-favourites/apply", methods=["POST"])
def forgotten_favourites_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _forgotten_job.result
    if result is None:
        return redirect(url_for("forgotten_favourites_picker"))

    result_uris = {t["uri"] for t in result["results"]}
    selected_uris = [uri for uri in request.form.getlist("track") if uri in result_uris]
    if not selected_uris:
        return redirect(url_for("forgotten_favourites_scan_result"))

    destination_mode = request.form.get("destination_mode")
    if destination_mode == "new":
        destination_name = request.form.get("destination_name", "").strip()
        if not destination_name:
            return redirect(url_for("forgotten_favourites_scan_result"))
        playlist_id = playlist_filter_module.create_playlist(sp, destination_name)
        playlist_name = destination_name
    else:
        playlist_id = request.form.get("destination_playlist_id")
        playlist_name = request.form.get("destination_playlist_name")
        if not playlist_id:
            return redirect(url_for("forgotten_favourites_scan_result"))

    added, skipped, local_skipped = playlist_filter_module.add_tracks_to_playlist(
        sp, playlist_id, selected_uris
    )
    _forgotten_job.result = None

    return render_template(
        "forgotten_favourites_done.html",
        added=added,
        skipped=skipped,
        local_skipped=local_skipped,
        playlist_id=playlist_id,
        playlist_name=playlist_name,
    )


# --- Find More Like This ---------------------------------------------------
# Recent music by artists similar to the ones in a playlist, from Last.fm
# and ListenBrainz similarity rather than Spotify's own recommendations.
# Artists already in your library are left out. Manual only, not a Cascade
# step.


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


@app.route("/find-more")
def find_more_picker():
    if not _credentials_configured():
        return render_template("find_more.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "find_more.html",
        needs_credentials=False,
        needs_lastfm=not _lastfm_configured(),
        logged_in=sp is not None,
        default_years=find_more_module.DEFAULT_YEARS,
        heard_playlists=_find_more_heard_playlists(sp) if sp is not None else None,
        snoozes=find_more_hidden_module.list_snoozes() if sp is not None else [],
        blocked=find_more_hidden_module.list_blocked() if sp is not None else [],
    )


@app.route("/find-more/unsnooze", methods=["POST"])
def find_more_unsnooze():
    if not _credentials_configured():
        return redirect(url_for("home"))
    if get_authenticated_client() is None:
        return redirect(url_for("login"))
    # uri as a form field rather than in the path - Spotify uris contain colons.
    uri = request.form.get("uri")
    if uri:
        find_more_hidden_module.unsnooze(uri)
    return redirect(url_for("find_more_picker"))


@app.route("/find-more/unblock", methods=["POST"])
def find_more_unblock():
    if not _credentials_configured():
        return redirect(url_for("home"))
    if get_authenticated_client() is None:
        return redirect(url_for("login"))
    key = request.form.get("key")
    if key:
        find_more_hidden_module.unblock(key)
    return redirect(url_for("find_more_picker"))


@app.route("/find-more/scan")
def find_more_scan():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    playlist_ids = [pid for pid in dict.fromkeys(request.args.getlist("playlist_id")) if pid]
    mode = request.args.get("mode")
    years_ok, years = _optional_positive_int("years")
    listeners_ok, max_listeners = _optional_positive_int("max_listeners")
    if not playlist_ids or mode not in find_more_module.MODES or not years_ok or not listeners_ok:
        return redirect(url_for("find_more_picker"))

    include_known = request.args.get("include_known") == "1"
    return _start_job(
        _find_more_job,
        _run_find_more_scan(playlist_ids, mode, years, max_listeners, include_known),
        status_url=url_for("find_more_scan_status"),
        cancel_url=url_for("find_more_scan_cancel"),
        result_url=url_for("find_more_scan_result"),
        back_url=url_for("find_more_picker"),
        heading="Finding more like this…",
        description="Finding similar artists, then checking Spotify for recent releases. The first run on a playlist takes a minute or two.",
    )


@app.route("/find-more/scan/status")
def find_more_scan_status():
    return jsonify(_find_more_job.status())


@app.route("/find-more/scan/cancel", methods=["POST"])
def find_more_scan_cancel():
    _find_more_job.cancel()
    return jsonify({"ok": True})


@app.route("/find-more/scan/result")
def find_more_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _find_more_job.result
    if result is None:
        return redirect(url_for("find_more_picker"))

    return render_template(
        "find_more_result.html",
        result=result,
        snooze_days=find_more_hidden_module.SNOOZE_DAYS,
        target_artists=find_more_module.TARGET_ARTISTS,
    )


@app.route("/find-more/apply", methods=["POST"])
def find_more_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _find_more_job.result
    if result is None:
        return redirect(url_for("find_more_picker"))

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
        return redirect(url_for("find_more_scan_result"))

    added = skipped = local_skipped = 0
    playlist_id = playlist_name = None
    if add_uris:
        destination_mode = request.form.get("destination_mode")
        if destination_mode == "new":
            destination_name = request.form.get("destination_name", "").strip()
            if not destination_name:
                return redirect(url_for("find_more_scan_result"))
            playlist_id = playlist_filter_module.create_playlist(sp, destination_name)
            playlist_name = destination_name
        else:
            playlist_id = request.form.get("destination_playlist_id")
            playlist_name = request.form.get("destination_playlist_name")
            if not playlist_id:
                return redirect(url_for("find_more_scan_result"))

        if result["mode"] == "albums":
            track_uris = find_more_module.album_track_uris(
                sp, [items_by_uri[u]["id"] for u in add_uris]
            )
        else:
            track_uris = add_uris
        added, skipped, local_skipped = playlist_filter_module.add_tracks_to_playlist(
            sp, playlist_id, track_uris
        )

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
        added=added,
        skipped=skipped,
        local_skipped=local_skipped,
        playlist_id=playlist_id,
        playlist_name=playlist_name,
        added_albums=len(add_uris) if result["mode"] == "albums" else 0,
        snoozed=snoozed,
        blocked=blocked,
        snooze_days=find_more_hidden_module.SNOOZE_DAYS,
    )


# --- Old Songs on Repeat ---------------------------------------------------
# The songs played most in a year (the current one by default) that were
# released before it, so the older songs that keep coming back can be added
# to a playlist. Plays come from the local scrobble history. Manual only,
# not a Cascade step.


@app.route("/old-songs")
def old_songs_picker():
    if not _credentials_configured():
        return render_template("old_songs.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "old_songs.html",
        needs_credentials=False,
        needs_lastfm=not _lastfm_configured(),
        logged_in=sp is not None,
        current_year=local_year.current_year(),
        max_results=old_songs_module.MAX_RESULTS,
    )


@app.route("/old-songs/scan")
def old_songs_scan():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    year = request.args.get("year", type=int)
    count = request.args.get("count", type=int)
    min_plays = request.args.get("min_plays", type=int)
    discovered_only = request.args.get("discovered_only") == "1"
    current_year = local_year.current_year()
    if (
        not year
        or not count
        or not 1970 <= year <= current_year
        or not 1 <= count <= old_songs_module.MAX_RESULTS
        or (min_plays is not None and min_plays < 1)
    ):
        return redirect(url_for("old_songs_picker"))

    return _start_job(
        _old_songs_job,
        _run_old_songs_scan(year, count, min_plays, discovered_only),
        status_url=url_for("old_songs_scan_status"),
        cancel_url=url_for("old_songs_scan_cancel"),
        result_url=url_for("old_songs_scan_result"),
        back_url=url_for("old_songs_picker"),
        heading="Looking for old songs on repeat…",
        description="Reading Last.fm and checking release years on Spotify. " + HISTORY_NOTE,
    )


@app.route("/old-songs/scan/status")
def old_songs_scan_status():
    return jsonify(_old_songs_job.status())


@app.route("/old-songs/scan/cancel", methods=["POST"])
def old_songs_scan_cancel():
    _old_songs_job.cancel()
    return jsonify({"ok": True})


@app.route("/old-songs/scan/result")
def old_songs_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _old_songs_job.result
    if result is None:
        return redirect(url_for("old_songs_picker"))

    return render_template(
        "old_songs_result.html",
        results=result["results"],
        unmatched=result["unmatched"],
        truncated=result["truncated"],
        scanned_count=result["scanned_count"],
        year=result["year"],
        count=result["count"],
        min_plays=result["min_plays"],
        discovered_only=result["discovered_only"],
    )


@app.route("/old-songs/apply", methods=["POST"])
def old_songs_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _old_songs_job.result
    if result is None:
        return redirect(url_for("old_songs_picker"))

    result_uris = {t["uri"] for t in result["results"]}
    selected_uris = [uri for uri in request.form.getlist("track") if uri in result_uris]
    if not selected_uris:
        return redirect(url_for("old_songs_scan_result"))

    destination_mode = request.form.get("destination_mode")
    if destination_mode == "new":
        destination_name = request.form.get("destination_name", "").strip()
        if not destination_name:
            return redirect(url_for("old_songs_scan_result"))
        playlist_id = playlist_filter_module.create_playlist(sp, destination_name)
        playlist_name = destination_name
    else:
        playlist_id = request.form.get("destination_playlist_id")
        playlist_name = request.form.get("destination_playlist_name")
        if not playlist_id:
            return redirect(url_for("old_songs_scan_result"))

    added, skipped, local_skipped = playlist_filter_module.add_tracks_to_playlist(
        sp, playlist_id, selected_uris
    )
    _old_songs_job.result = None

    return render_template(
        "old_songs_done.html",
        added=added,
        skipped=skipped,
        local_skipped=local_skipped,
        playlist_id=playlist_id,
        playlist_name=playlist_name,
    )


# --- Ranking Check -------------------------------------------------------
# Finds songs whose ranking playlist (best to worst, e.g. "one" to "four")
# doesn't match the yearly playlist's order or how much they're played.
# A move between ranking playlists is a button per song, and the page comes
# back to the results afterwards so several can be worked through in one
# go; reordering the yearly playlist is left to the user. Manual only, not
# a Cascade step.


@app.route("/ranking-check")
def ranking_check_picker():
    if not _credentials_configured():
        return render_template("ranking_check.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "ranking_check.html",
        needs_credentials=False,
        needs_lastfm=not _lastfm_configured(),
        logged_in=sp is not None,
        default_prefs=_default_preferences("ranking_check", sp),
        periods=ranking_check_module.PERIODS,
        default_period=ranking_check_module.DEFAULT_PERIOD,
        dismissals=ranking_dismissals_module.list_active() if sp is not None else [],
        dismiss_months=ranking_dismissals_module.DISMISS_MONTHS,
        current_year=local_year.current_year(),
    )


@app.route("/ranking-check/scan")
def ranking_check_scan():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    tier_ids = request.args.getlist("tier_id")
    year_id = request.args.get("year_id")
    period = request.args.get("period", ranking_check_module.DEFAULT_PERIOD)
    if len(tier_ids) < 2 or not all(tier_ids) or not year_id:
        return redirect(url_for("ranking_check_picker"))

    return _start_job(
        _ranking_job,
        _run_ranking_check_scan(tier_ids, year_id, period, request.args.get("only_added") == "1"),
        status_url=url_for("ranking_check_scan_status"),
        cancel_url=url_for("ranking_check_scan_cancel"),
        result_url=url_for("ranking_check_scan_result"),
        back_url=url_for("ranking_check_picker"),
        heading="Checking your rankings…",
        description="Reading Last.fm and comparing your ranking playlists. " + HISTORY_NOTE,
    )


@app.route("/ranking-check/scan/status")
def ranking_check_scan_status():
    return jsonify(_ranking_job.status())


@app.route("/ranking-check/scan/cancel", methods=["POST"])
def ranking_check_scan_cancel():
    _ranking_job.cancel()
    return jsonify({"ok": True})


@app.route("/ranking-check/scan/result")
def ranking_check_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _ranking_job.result
    if result is None:
        return redirect(url_for("ranking_check_picker"))

    played_more = request.args.get("played_more") == "1"
    shown = ranking_check_module.view(result["results"], played_more)
    return render_template(
        "ranking_check_result.html",
        unranked_days=ranking_check_module.UNRANKED_TAIL_DAYS,
        demotion_min_days=ranking_check_module.DEMOTION_MIN_DAYS,
        **{
            **result,
            "results": shown["results"],
            "total_flagged": shown["total"],
            "played_more": played_more,
            "all_total": len(result["results"]),
            "played_more_total": ranking_check_module.view(result["results"], True)["total"],
        },
    )


def _ranking_check_entry(key: str | None):
    """The result entry for key from the last scan, or None."""
    result = _ranking_job.result
    if result is None or not key:
        return None
    return next((r for r in result["results"] if r["key"] == key), None)


def _ranking_check_back(entry: dict | None):
    """Back to the results, in the view the form was posted from, at the
    song's card."""
    played_more = request.form.get("played_more") == "1"
    url = url_for("ranking_check_scan_result", played_more=1) if played_more else url_for("ranking_check_scan_result")
    if entry is not None:
        url += "#song-" + entry["key"].replace(":", "-")
    return redirect(url)


@app.route("/ranking-check/move", methods=["POST"])
def ranking_check_move():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    # The results page sends moves with fetch and updates the card in place,
    # so it asks for JSON; a plain form post (no JavaScript) still gets
    # sent back to the results.
    wants_json = request.accept_mimetypes.best_match(["application/json", "text/html"]) == "application/json"
    entry = _ranking_check_entry(request.form.get("key"))
    tier = request.form.get("tier", type=int)
    move = next((m for m in entry["moves"] if m["tier"] == tier), None) if entry else None
    if entry is None or entry["status"] is not None or move is None:
        if wants_json:
            return jsonify({"ok": False, "error": "That song can't be moved from here - reload the results."}), 409
        return _ranking_check_back(entry)

    tiers = _ranking_job.result["tiers"]
    try:
        history_id = ranking_check_module.move_song(sp, entry, tiers, tier)
    except Exception:
        if not wants_json:
            raise
        logger.exception("ranking check: moving '%s' failed", entry["name"])
        return jsonify({"ok": False, "error": "Spotify didn't accept the move - try again."}), 502
    verb = move["label"].split(" ", 1)[0]
    done = {"Add": "Added to", "Keep": "Now only in", "Move": "Moved to"}[verb]
    entry["status"] = {"kind": "moved", "text": f"{done} {tiers[tier]['name']}", "history_id": history_id}
    if wants_json:
        return jsonify({"ok": True, "status": entry["status"], "removal_history_url": url_for("removal_history")})
    return _ranking_check_back(entry)


@app.route("/ranking-check/dismiss", methods=["POST"])
def ranking_check_dismiss():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    entry = _ranking_check_entry(request.form.get("key"))
    if entry is None or entry["status"] is not None:
        return _ranking_check_back(entry)

    until = ranking_dismissals_module.dismiss(entry)
    entry["status"] = {"kind": "dismissed", "until": until}
    return _ranking_check_back(entry)


@app.route("/ranking-check/restore", methods=["POST"])
def ranking_check_restore():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    key = request.form.get("key")
    if key:
        ranking_dismissals_module.restore([key])

    # Undo from the results page goes back there; a restore from the
    # dismissed list on the picker stays on the picker.
    entry = _ranking_check_entry(key)
    if request.form.get("from") == "result" and entry is not None:
        if entry["status"] and entry["status"]["kind"] == "dismissed":
            entry["status"] = None
        return _ranking_check_back(entry)
    return redirect(url_for("ranking_check_picker"))


# --- Playlist Overlap -----------------------------------------------------
# One playlist (by default the yearly one) drawn as a band per song, each
# coloured by which of a set of other playlists (by default the ranking
# playlists) it's in. The colour playlists default to Ranking Check's saved
# default rather than one of their own, so the ranking playlists are only
# set in one place. Read-only and manual only, not a Cascade step.


@app.route("/playlist-overlap")
def playlist_overlap_picker():
    if not _credentials_configured():
        return render_template("playlist_overlap.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_overlap.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=_default_preferences("ranking_check", sp),
        max_colours=playlist_overlap_module.MAX_COLOUR_PLAYLISTS,
        current_year=local_year.current_year(),
    )


@app.route("/playlist-overlap/scan")
def playlist_overlap_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    main_id = request.args.get("main_id")
    colour_ids = list(dict.fromkeys(request.args.getlist("colour_id")))
    if (
        not main_id
        or not colour_ids
        or len(colour_ids) > playlist_overlap_module.MAX_COLOUR_PLAYLISTS
        or not all(colour_ids)
        or main_id in colour_ids
    ):
        return redirect(url_for("playlist_overlap_picker"))

    return _start_job(
        _overlap_job,
        _run_playlist_overlap(main_id, colour_ids),
        status_url=url_for("playlist_overlap_scan_status"),
        cancel_url=url_for("playlist_overlap_scan_cancel"),
        result_url=url_for("playlist_overlap_scan_result"),
        back_url=url_for("playlist_overlap_picker"),
        heading="Reading your playlists…",
        description="Reading the playlist and the playlists to colour it by. Playlists that haven't changed since last time come straight from the cache.",
    )


@app.route("/playlist-overlap/scan/status")
def playlist_overlap_scan_status():
    return jsonify(_overlap_job.status())


@app.route("/playlist-overlap/scan/cancel", methods=["POST"])
def playlist_overlap_scan_cancel():
    _overlap_job.cancel()
    return jsonify({"ok": True})


@app.route("/playlist-overlap/scan/result")
def playlist_overlap_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _overlap_job.result
    if result is None:
        return redirect(url_for("playlist_overlap_picker"))
    return render_template("playlist_overlap_result.html", **result)


# --- Listening Visuals ----------------------------------------------------
# Read-only, artistic views of Last.fm listening history, drawn from the
# local scrobble store. One page with a switcher between visualisations.
# The chosen visualisation and range are remembered in the browser, and
# days/times are worked out there too (in its local time zone - the server
# runs in UTC), so the bare page just hands off to the browser, which
# redirects to the last-used visualisation's prepare route with UTC
# timestamps. Manual only, not a Cascade step.

LISTENING_VISUALS = [
    {
        "key": "shape",
        "label": "Listening Shape",
        "prepare_endpoint": "listening_shape_prepare",
        "default_range": "30",
    },
    {
        "key": "river",
        "label": "Artist river",
        "prepare_endpoint": "artist_river_prepare",
        "default_range": "12m",
    },
    {
        "key": "month",
        "label": "Colour of your month",
        "prepare_endpoint": "colour_month_prepare",
        "default_range": "month",
    },
]


def _listening_visuals_template(**context):
    visuals = [
        {
            "key": v["key"],
            "label": v["label"],
            "prepare_url": url_for(v["prepare_endpoint"]),
            "default_range": v["default_range"],
        }
        for v in LISTENING_VISUALS
    ]
    return render_template("listening_visuals.html", visuals=visuals, **context)


@app.route("/listening-visuals")
def listening_visuals():
    if not _credentials_configured():
        return _listening_visuals_template(needs_credentials=True, view=None)

    sp = get_authenticated_client()
    return _listening_visuals_template(
        needs_credentials=False,
        needs_lastfm=not _lastfm_configured(),
        logged_in=sp is not None,
        view=None,
    )


def _visual_settings(default_range: str) -> dict:
    """The range a prepare route was asked for, as the browser described
    it - handed back to the page so its controls show what's displayed."""
    return {
        "range": request.args.get("range", default_range),
        "start": request.args.get("start", ""),
        "end": request.args.get("end", ""),
        "month": request.args.get("month", ""),
    }


@app.route("/listening-visuals/shape/prepare")
def listening_shape_prepare():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("listening_visuals"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    from_ts = request.args.get("from_ts", type=int)
    to_ts = request.args.get("to_ts", type=int)
    # A day of slack for daylight saving changes, since the browser picks
    # the range in local days.
    max_span = (listening_shape_module.MAX_DAYS + 1) * 24 * 60 * 60
    if from_ts is None or to_ts is None or not 0 < to_ts - from_ts <= max_span:
        return redirect(url_for("listening_visuals"))
    return _start_job(
        _visuals_job,
        _run_listening_shape(from_ts, to_ts, _visual_settings("30")),
        status_url=url_for("listening_visuals_status"),
        cancel_url=url_for("listening_visuals_cancel"),
        result_url=url_for("listening_shape"),
        back_url=url_for("home"),
        heading="Loading Listening Shape…",
        description="Reading Last.fm and album art colours. " + HISTORY_NOTE,
    )


@app.route("/listening-visuals/river/prepare")
def artist_river_prepare():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("listening_visuals"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    # No maximum span - the river can show all time (from_ts 0), which is
    # bucketed by month in the browser past two years.
    from_ts = request.args.get("from_ts", type=int)
    to_ts = request.args.get("to_ts", type=int)
    if from_ts is None or to_ts is None or from_ts < 0 or to_ts <= from_ts:
        return redirect(url_for("listening_visuals"))

    return _start_job(
        _visuals_job,
        _run_artist_river(from_ts, to_ts, _visual_settings("12m")),
        status_url=url_for("listening_visuals_status"),
        cancel_url=url_for("listening_visuals_cancel"),
        result_url=url_for("artist_river"),
        back_url=url_for("home"),
        heading="Loading Artist river…",
        description="Reading Last.fm. " + HISTORY_NOTE,
    )


@app.route("/listening-visuals/river")
def artist_river():
    result = _visuals_job.result
    if not _credentials_configured() or result is None or result.get("view") != "river":
        return redirect(url_for("listening_visuals"))

    return _listening_visuals_template(
        needs_credentials=False,
        needs_lastfm=False,
        logged_in=True,
        view="river",
        river=result,
    )


@app.route("/listening-visuals/month/prepare")
def colour_month_prepare():
    if not _credentials_configured() or not _lastfm_configured():
        return redirect(url_for("listening_visuals"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    from_ts = request.args.get("from_ts", type=int)
    to_ts = request.args.get("to_ts", type=int)
    # One calendar month, plus a day of slack for daylight saving changes.
    if from_ts is None or to_ts is None or not 0 < to_ts - from_ts <= 32 * 24 * 60 * 60:
        return redirect(url_for("listening_visuals"))

    return _start_job(
        _visuals_job,
        _run_colour_month(from_ts, to_ts, _visual_settings("month")),
        status_url=url_for("listening_visuals_status"),
        cancel_url=url_for("listening_visuals_cancel"),
        result_url=url_for("colour_month"),
        back_url=url_for("home"),
        heading="Loading Colour of your month…",
        description="Reading Last.fm and album art colours. " + HISTORY_NOTE,
    )


@app.route("/listening-visuals/month")
def colour_month():
    result = _visuals_job.result
    if not _credentials_configured() or result is None or result.get("view") != "month":
        return redirect(url_for("listening_visuals"))

    return _listening_visuals_template(
        needs_credentials=False,
        needs_lastfm=False,
        logged_in=True,
        view="month",
        month=result,
    )


@app.route("/listening-visuals/status")
def listening_visuals_status():
    return jsonify(_visuals_job.status())


@app.route("/listening-visuals/cancel", methods=["POST"])
def listening_visuals_cancel():
    _visuals_job.cancel()
    return jsonify({"ok": True})


@app.route("/listening-visuals/shape")
def listening_shape():
    result = _visuals_job.result
    if not _credentials_configured() or result is None or result.get("view") != "shape":
        return redirect(url_for("listening_visuals"))

    return _listening_visuals_template(
        needs_credentials=False,
        needs_lastfm=False,
        logged_in=True,
        view="shape",
        shape=result,
        max_days=listening_shape_module.MAX_DAYS,
    )


# --- Playlist Prepend -----------------------------------------------------


@app.route("/playlist-prepend")
def playlist_prepend_picker():
    if not _credentials_configured():
        return render_template("playlist_prepend.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "playlist_prepend.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_prefs=_default_preferences("playlist_prepend", sp),
    )


@app.route("/playlist-prepend/scan")
def playlist_prepend_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    source_id = request.args.get("source_id")
    destination_id = request.args.get("destination_id")
    if not source_id or not destination_id or source_id == destination_id:
        return redirect(url_for("playlist_prepend_picker"))

    return _start_job(
        _prepend_job,
        _run_playlist_prepend_scan(source_id, destination_id),
        status_url=url_for("playlist_prepend_scan_status"),
        cancel_url=url_for("playlist_prepend_scan_cancel"),
        result_url=url_for("playlist_prepend_scan_result"),
        back_url=url_for("playlist_prepend_picker"),
        heading="Scanning playlists…",
        description="Reading both playlists to see which tracks would be new. This can take a few minutes for large libraries.",
    )


@app.route("/playlist-prepend/scan/status")
def playlist_prepend_scan_status():
    return jsonify(_prepend_job.status())


@app.route("/playlist-prepend/scan/cancel", methods=["POST"])
def playlist_prepend_scan_cancel():
    _prepend_job.cancel()
    return jsonify({"ok": True})


@app.route("/playlist-prepend/scan/result")
def playlist_prepend_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _prepend_job.result
    if result is None:
        return redirect(url_for("playlist_prepend_picker"))

    return render_template(
        "playlist_prepend_result.html",
        to_add=result["to_add"],
        duplicates=result["duplicates"],
        local_skipped=result["local_skipped"],
        source_name=result["source_name"],
        destination_name=result["destination_name"],
    )


@app.route("/playlist-prepend/add", methods=["POST"])
def playlist_prepend_add():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _prepend_job.result
    if result is None:
        return redirect(url_for("playlist_prepend_picker"))

    to_add_by_uri = {t["uri"]: t for t in result["to_add"]}
    selected_uris = [uri for uri in request.form.getlist("track") if uri in to_add_by_uri]
    track_details = [to_add_by_uri[uri] for uri in selected_uris]

    added = playlist_prepend_module.prepend_tracks_to_playlist(
        sp, result["destination_id"], selected_uris, track_details
    )

    # Only after the add has succeeded, and only the tracks that were
    # actually added (unticked, duplicate and local-file tracks stay put).
    removed = 0
    remove_error = False
    if request.form.get("remove_from_source") and selected_uris:
        try:
            playlist_cleanup_module.remove_tracks(
                sp, result["source_id"], selected_uris, source="Playlist Prepend"
            )
            removed = len(selected_uris)
        except Exception:
            logger.warning(
                "prepend: added %d track(s) but removing them from source playlist %s failed",
                added,
                result["source_id"],
                exc_info=True,
            )
            remove_error = True

    destination_name = result["destination_name"]
    source_name = result["source_name"]
    _prepend_job.result = None

    return render_template(
        "playlist_prepend_done.html",
        added=added,
        playlist_id=result["destination_id"],
        destination_name=destination_name,
        source_name=source_name,
        removed=removed,
        remove_error=remove_error,
    )


# --- Playlist Reorder ------------------------------------------------


def _parse_reorder_request(args) -> dict | None:
    """The scan's form values, or None if they aren't a valid request."""
    playlist_id = args.get("playlist_id")
    mode = args.get("mode")
    if not playlist_id or mode not in ("sort", "shuffle"):
        return None
    if mode == "shuffle":
        algorithm = args.get("algorithm")
        if algorithm not in playlist_reorder_module.SHUFFLE_ALGORITHMS:
            return None
        return {"playlist_id": playlist_id, "mode": mode, "sort_keys": [], "algorithm": algorithm}

    fields = args.getlist("sort_field")
    directions = args.getlist("sort_dir")
    if not fields or len(fields) != len(directions) or len(set(fields)) != len(fields):
        return None
    for field, direction in zip(fields, directions):
        if field not in playlist_reorder_module.SORT_FIELDS or direction not in ("asc", "desc"):
            return None
        if field == "plays" and not _lastfm_configured():
            return None
    return {
        "playlist_id": playlist_id,
        "mode": mode,
        "sort_keys": list(zip(fields, directions)),
        "algorithm": None,
    }


@app.route("/playlist-reorder")
def playlist_reorder_picker():
    if not _credentials_configured():
        return render_template("playlist_reorder.html", needs_credentials=True)

    sp = get_authenticated_client()
    sort_fields = {
        field: info
        for field, info in playlist_reorder_module.SORT_FIELDS.items()
        if field != "plays" or _lastfm_configured()
    }
    return render_template(
        "playlist_reorder.html",
        needs_credentials=False,
        logged_in=sp is not None,
        sort_fields=sort_fields,
        shuffle_algorithms=playlist_reorder_module.SHUFFLE_ALGORITHMS,
    )


@app.route("/playlist-reorder/scan")
def playlist_reorder_scan():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    parsed = _parse_reorder_request(request.args)
    if parsed is None:
        return redirect(url_for("playlist_reorder_picker"))

    return _start_job(
        _reorder_job,
        _run_playlist_reorder_scan(
            parsed["playlist_id"], parsed["mode"], parsed["sort_keys"], parsed["algorithm"]
        ),
        status_url=url_for("playlist_reorder_scan_status"),
        cancel_url=url_for("playlist_reorder_scan_cancel"),
        result_url=url_for("playlist_reorder_scan_result"),
        back_url=url_for("playlist_reorder_picker"),
        heading="Reading the playlist…",
        description="Reading the playlist, and looking up whatever the new order needs (genres, Last.fm plays). Nothing changes yet.",
    )


@app.route("/playlist-reorder/scan/status")
def playlist_reorder_scan_status():
    return jsonify(_reorder_job.status())


@app.route("/playlist-reorder/scan/cancel", methods=["POST"])
def playlist_reorder_scan_cancel():
    _reorder_job.cancel()
    return jsonify({"ok": True})


@app.route("/playlist-reorder/scan/result")
def playlist_reorder_scan_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _reorder_job.result
    if result is None:
        return redirect(url_for("playlist_reorder_picker"))

    tracks, proposal = result["tracks"], result["proposal"]
    rows = [
        {"position": position + 1, "was": original + 1, "track": tracks[original]}
        for position, original in enumerate(proposal)
    ]
    changed = proposal != list(range(len(proposal)))
    default_name = f"{result['name']} ({result['description']})"[:100]
    return render_template(
        "playlist_reorder_result.html",
        name=result["name"],
        description=result["description"],
        rows=rows,
        changed=changed,
        moves=len(playlist_reorder_module.plan_moves(proposal)) if changed else 0,
        local_count=sum(1 for t in tracks if t.get("is_local")),
        can_reroll=result["mode"] == "shuffle",
        default_name=default_name,
    )


@app.route("/playlist-reorder/reroll", methods=["POST"])
def playlist_reorder_reroll():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _reorder_job.result
    if result is None:
        return redirect(url_for("playlist_reorder_picker"))
    if result["mode"] == "shuffle":
        _set_reorder_proposal(result, playlist_reorder_module.new_seed())
    return redirect(url_for("playlist_reorder_scan_result"))


@app.route("/playlist-reorder/apply", methods=["POST"])
def playlist_reorder_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    result = _reorder_job.result
    destination = request.form.get("destination")
    new_name = (request.form.get("name") or "").strip()[:100]
    if result is None or destination not in ("in_place", "new") or (destination == "new" and not new_name):
        return redirect(url_for("playlist_reorder_picker"))

    return _start_job(
        _reorder_apply_job,
        _run_playlist_reorder_apply(result, destination, new_name),
        status_url=url_for("playlist_reorder_apply_status"),
        cancel_url=url_for("playlist_reorder_apply_cancel"),
        result_url=url_for("playlist_reorder_apply_result"),
        back_url=url_for("playlist_reorder_picker"),
        heading="Reordering…" if destination == "in_place" else "Creating the playlist…",
        description=(
            "Moving songs into place, a few at a time. The playlist was snapshotted first, "
            "so cancelling partway leaves it half done but recoverable from Snapshots."
            if destination == "in_place"
            else "Writing the new playlist."
        ),
    )


@app.route("/playlist-reorder/apply/status")
def playlist_reorder_apply_status():
    return jsonify(_reorder_apply_job.status())


@app.route("/playlist-reorder/apply/cancel", methods=["POST"])
def playlist_reorder_apply_cancel():
    _reorder_apply_job.cancel()
    return jsonify({"ok": True})


@app.route("/playlist-reorder/apply/result")
def playlist_reorder_apply_result():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    done = _reorder_apply_job.result
    if done is None:
        return redirect(url_for("playlist_reorder_picker"))
    return render_template("playlist_reorder_done.html", **done)


# --- Cascade ---------------------------------------------------------


@app.route("/cascade")
def cascade_picker():
    if not _credentials_configured():
        return render_template("cascade.html", needs_credentials=True)

    sp = get_authenticated_client()
    return render_template(
        "cascade.html",
        needs_credentials=False,
        logged_in=sp is not None,
        default_cascade=_default_cascade_steps(sp),
        default_cascade_types=_default_preferences("cascade", sp),
        field_operators=playlist_filter_module.FIELD_OPERATORS,
        current_year=local_year.current_year(),
    )


def _start_cascade_run(steps: list[dict]):
    return _start_job(
        _cascade_job,
        _run_cascade_prefetch(cascade_module.CascadeRun(steps)),
        status_url=url_for("cascade_scan_status"),
        cancel_url=url_for("cascade_scan_cancel"),
        result_url=url_for("cascade_step"),
        back_url=url_for("cascade_picker"),
        heading="Fetching playlists…",
        description="Reading your playlists. This can take a few minutes for large libraries.",
    )


@app.route("/cascade/start", methods=["POST"])
def cascade_start():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    try:
        steps = json.loads(request.form.get("steps", "[]"))
    except (TypeError, ValueError):
        steps = []
    if not steps:
        return redirect(url_for("cascade_picker"))

    return _start_cascade_run(steps)


@app.route("/cascade/start-default", methods=["POST"])
def cascade_start_default():
    """Runs the saved default Cascade as-is, from the page's read-only view.
    Converted to run-ready steps here, the same way the daily auto-scan
    does, so the page doesn't have to build each step's form first."""
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    steps = cascade_scheduler.canonicalize_default_cascade(_default_cascade_steps(sp) or [])
    if not steps:
        return redirect(url_for("cascade_picker"))

    return _start_cascade_run(steps)


@app.route("/cascade/resume-auto")
def cascade_resume_auto():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    pending = cascade_scheduler.load_pending_review()
    if not pending or not pending.get("steps"):
        return redirect(url_for("cascade_picker"))

    return _start_cascade_run(pending["steps"])


@app.route("/cascade/auto/run-now", methods=["POST"])
def cascade_auto_run_now():
    """Runs the scheduled scan now, after it failed. Anything it finds waits
    in the notifications, as if it had run on time."""
    if not _credentials_configured():
        return redirect(url_for("home"))
    if get_authenticated_client() is None:
        return redirect(url_for("login"))

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        cascade_scheduler.scan(sp, _default_cascade_steps, cancel_check)

    return _start_job(
        _cascade_auto_job,
        target,
        status_url=url_for("cascade_auto_status"),
        cancel_url=url_for("cascade_auto_cancel"),
        result_url=url_for("notifications"),
        back_url=url_for("notifications"),
        heading="Scanning…",
        description="Checking every step of your default Cascade. Nothing is changed: anything it finds is there for you to review afterwards.",
    )


@app.route("/cascade/auto/status")
def cascade_auto_status():
    return jsonify(_cascade_auto_job.status())


@app.route("/cascade/auto/cancel", methods=["POST"])
def cascade_auto_cancel():
    _cascade_auto_job.cancel()
    return jsonify({"ok": True})


@app.route("/cascade/scan/status")
def cascade_scan_status():
    return jsonify(_cascade_job.status())


@app.route("/cascade/scan/cancel", methods=["POST"])
def cascade_scan_cancel():
    _cascade_job.cancel()
    return jsonify({"ok": True})


@app.route("/cascade/step")
def cascade_step():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    if _cascade_run is None:
        return redirect(url_for("cascade_picker"))
    if _cascade_run.is_done:
        return redirect(url_for("cascade_done"))

    template_name, context = _cascade_step_view(sp, _cascade_run)
    return render_template(template_name, **context)


@app.route("/cascade/step/apply", methods=["POST"])
def cascade_step_apply():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    if _cascade_run is None:
        return redirect(url_for("cascade_picker"))

    _cascade_run.apply_current(sp, request.form)

    if _cascade_run.is_done:
        return redirect(url_for("cascade_done"))
    return redirect(url_for("cascade_step"))


@app.route("/cascade/done")
def cascade_done():
    if not _credentials_configured():
        return redirect(url_for("home"))

    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login"))

    if _cascade_run is None:
        return redirect(url_for("cascade_picker"))

    cascade_scheduler.clear_pending_review()
    return render_template("cascade_done.html", summaries=_cascade_run.summaries)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8888, debug=True, threaded=True)
