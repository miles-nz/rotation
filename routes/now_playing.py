"""Now playing (the homepage).

The page polls /api/now-playing, less often in the background, and asks for a
song's details when it shows a new one. A change to a playlist is only ever sent
after a confirm step on the page."""

from __future__ import annotations

import logging
import re

from flask import Blueprint, jsonify, request
import requests
from spotipy import SpotifyException

import lastfm.song_tags as song_tags_module
import playlists.song_details as song_details_module
import playlists.song_facts as song_facts_module
import playlists.year_lists as year_lists_module
import spotify.now_playing as now_playing_module
from spotify.spotify_client import get_authenticated_client
from web.defaults import stored_default
from web.login_check import lastfm_configured

logger = logging.getLogger(__name__)

bp = Blueprint("now_playing", __name__)


def _ranking_tiers() -> list[dict]:
    """Your ranking playlists, best first, as saved for Ranking Check."""
    return [t for t in stored_default("ranking_check") or [] if t.get("id")]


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


@bp.route("/api/now-playing")
def state():
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401
    return jsonify(now_playing_module.get_state(sp))


@bp.route("/api/now-playing/song")
def song():
    _, track, error = _shown_song()
    if error:
        return error
    tiers = _ranking_tiers()
    year_lists = year_lists_module.linked()
    # Started before reading, so "updating" covers anything it changes after.
    updating = song_details_module.refresh_in_background(
        lambda: get_authenticated_client(long_running=True), tiers, year_lists, lastfm_configured()
    )
    return jsonify(
        {
            **song_details_module.details(track, tiers, year_lists),
            "artist": (track["artist_names"] or [""])[0],
            "facts": song_facts_module.for_song(track),
            "updating": updating,
        }
    )


@bp.route("/api/now-playing/tags")
def tags():
    """Apart from the rest of the song's details, since Last.fm can take a
    couple of seconds."""
    _, track, error = _shown_song()
    if error:
        return error
    tags = []
    if lastfm_configured():
        try:
            tags = song_tags_module.for_song(track)
        except (requests.RequestException, RuntimeError) as exc:
            # Not the message, which can have the API key in it.
            logger.warning("now playing: couldn't get tags for '%s' (%s)", track["name"], type(exc).__name__)
    return jsonify({"tags": tags})


@bp.route("/now-playing/control", methods=["POST"])
def control():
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


@bp.route("/now-playing/rank", methods=["POST"])
def rank():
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


@bp.route("/now-playing/add", methods=["POST"])
def add():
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
