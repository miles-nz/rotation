"""The pages only the test server has: /demo, which changes what's playing
and what goes wrong, and the covers."""

from __future__ import annotations

import os
import sys
import threading

from flask import Response, jsonify, redirect, render_template_string, request, session, url_for

import core.cascade_scheduler as cascade_scheduler
import core.job_failures as job_failures
import core.settings_store as settings_store
import lastfm.scrobble_fixes as scrobble_fixes
import spotify.now_playing as now_playing
from covers import NAMED, draw
from library import ME

PLAY = {
    "playing": "Playing", "paused": "Paused", "last": "Nothing playing, showing the last song", "nothing": "Nothing played lately",
    "advert": "An advert", "podcast": "A podcast", "gone": "Paused, and the device has gone",
}
CONNECTION = {"ok": "Working", "slow": "Slow", "failing": "Failing", "rate_limited": "Rate limited for an hour"}
NOTIFICATIONS = {
    "snapshot_failed": "Snapshots failed", "cascade_failed": "Cascade scan failed",
    "cascade_review": "Cascade has changes to review", "scrobble_fixes": "Scrobbles to fix",
}

_PAGE = """
{% extends "base.html" %}
{% block title %}Test server{% endblock %}
{% block content %}
<h1>Test server</h1>
<form method="post" action="{{ url_for('demo_set') }}">
  <p><label>Playback <select name="play">
    {% for key, label in play.items() %}<option value="{{ key }}" {{ 'selected' if key == now.play }}>{{ label }}</option>{% endfor %}
  </select></label></p>
  <p><label>Song <select name="song">
    <option value="">Leave as it is ({{ now.song }})</option>
    {% for song in songs %}<option value="{{ song.uri }}">{{ song.label }}</option>{% endfor %}
  </select></label></p>
  <p><label>Spotify <select name="spotify">
    {% for key, label in connection.items() %}<option value="{{ key }}" {{ 'selected' if key == now.spotify }}>{{ label }}</option>{% endfor %}
  </select></label></p>
  <input type="hidden" name="notify" value="">
  {% for key, label in notifications.items() %}
  <p><label><input type="checkbox" name="notify" value="{{ key }}" {{ 'checked' if key in now.notify }}> {{ label }}</label></p>
  {% endfor %}
  <p><button class="button" type="submit">Apply</button></p>
</form>
<form method="post" action="{{ url_for('demo_finish_song') }}"><p><button class="button secondary" type="submit">Play this song to the end</button></p></form>
<form method="post" action="{{ url_for('demo_reset') }}"><p><button class="button secondary" type="submit">Reset everything</button></p></form>
{% endblock %}
"""

_RESTARTING = """<!doctype html><title>Resetting</title><p>Resetting&hellip;</p>
<script>
const wait = () => fetch("/demo/state").then(r => r.json()).then(s => s.started === {{ started|tojson }} ? Promise.reject() : location.replace("/demo"))
  .catch(() => setTimeout(wait, 300));
wait();
</script>"""


def add_to(app_module, library, spotify, connection) -> None:
    # Not at the top: serve.py swaps Spotify for the made-up one before these are imported.
    from web.appearance import THEMES
    from web.defaults import default_cascade_steps
    from web.login_check import PUBLIC_ENDPOINTS
    from web.navigation import current_notifications

    app = app_module.app

    def page(rule: str, **options):
        def register(view):
            app.add_url_rule(rule, view.__name__, view, **options)
            PUBLIC_ENDPOINTS.add(view.__name__)
            return view

        return register

    # --- Logging in, without Spotify ---

    @app.before_request
    def demo_sign_in():
        if not session.get("demo_logged_out"):
            session["user_id"] = ME

    # It has to run before the app's own check, which was added first.
    checks = app.before_request_funcs[None]
    checks.insert(0, checks.pop())

    def login():
        session.pop("demo_logged_out", None)
        return redirect(url_for("home.page"))

    real_logout = app.view_functions["login.logout"]

    def logout():
        response = real_logout()
        session["demo_logged_out"] = True
        return response

    app.view_functions["login.login"] = app.view_functions["login.callback"] = login
    app.view_functions["login.logout"] = logout

    # --- Covers ---

    @page("/demo/cover/<name>/<int:size>.png")
    def demo_cover(name: str, size: int):
        if size not in (64, 300, 640):
            return "No such size", 404
        return Response(draw(name, size), mimetype="image/png", headers={"Access-Control-Allow-Origin": "*"})

    # --- Controls ---

    def cover_of(track: dict) -> str:
        images = track["album"]["images"]
        return images[0]["url"].split("/")[-2] if images else "none"

    def songs() -> list[dict]:
        """One for each special cover, then the awkward titles."""
        by_cover = {}
        for track in library.tracks.values():
            by_cover.setdefault(cover_of(track), track)
        picked = [(f"Cover: {name}", by_cover[name]) for name in [*NAMED, "none"]]
        picked += [(t["name"][:60], t) for t in library._own if t["track_number"] == 2][0::3][:6]
        picked += [("A local file", library.local[0])]
        return [{"label": label, "uri": track["uri"], "cover": cover_of(track)} for label, track in picked]

    def song_now() -> dict:
        return spotify._queue[spotify._position]

    def state() -> dict:
        notify = [n["kind"] for n in current_notifications()]
        track = song_now()
        return {
            "play": spotify.play, "song": track["name"], "uri": track["uri"], "cover": cover_of(track),
            "spotify": connection.state, "notify": notify, "theme": settings_store.get("theme"), "started": library.now,
        }

    def set_notifications(wanted: set[str]) -> None:
        """Made the way they really are, so the pages they lead to work."""
        for kind, job in (("snapshot_failed", job_failures.SNAPSHOT), ("cascade_failed", job_failures.CASCADE_SCAN)):
            (job_failures.record if kind in wanted else job_failures.clear)(job)
        if "cascade_review" not in wanted:
            cascade_scheduler.clear_pending_review()
        elif cascade_scheduler.load_pending_review() is None:
            failed = "cascade_failed" in wanted
            cascade_scheduler.scan(spotify, default_cascade_steps)
            if failed:  # a scan that works clears it
                job_failures.record(job_failures.CASCADE_SCAN)
        if "scrobble_fixes" not in wanted:
            scrobble_fixes.FIXES_PATH.unlink(missing_ok=True)
        elif not scrobble_fixes.pending_count():
            scrobble_fixes.FIXES_PATH.unlink(missing_ok=True)
            scrobble_fixes.scan(spotify)

    @page("/demo")
    def demo():
        return render_template_string(
            _PAGE, play=PLAY, connection=CONNECTION, notifications=NOTIFICATIONS, songs=songs(), now=state()
        )

    @page("/demo/state")
    def demo_state():
        return jsonify(state())

    @page("/demo/playlists")
    def demo_playlists():
        """What's in every playlist now, to check what a tool did."""
        found = {
            p["name"]: {"id": p["id"], "uris": [e["track"]["uri"] for e in p["entries"]]} for p in library.playlists.values()
        }
        return jsonify({**found, "Liked Songs": {"id": None, "uris": [e["track"]["uri"] for e in library.liked]}})

    @page("/demo/set", methods=["GET", "POST"])
    def demo_set():
        """Changes only what it's given: play, song (a uri), cover (a name in
        covers.NAMED, or "none"), spotify, theme, and notify (repeated, or
        empty for none). A GET, for doing it from a script, answers with the
        state instead of going back to the page."""
        given = request.values
        allowed = {"play": PLAY, "spotify": CONNECTION, "theme": THEMES, "cover": [*NAMED, "none"]}
        for name, choices in allowed.items():
            if name in given and given[name] not in choices:
                return jsonify({"error": f"{name} must be one of: {', '.join(choices)}"}), 400
        wanted = set(given.getlist("notify")) - {""}
        if wanted - set(NOTIFICATIONS):
            return jsonify({"error": f"notify must be from: {', '.join(NOTIFICATIONS)}"}), 400
        uri = given.get("song") or next((s["uri"] for s in songs() if s["cover"] == given.get("cover")), None)
        if uri and uri not in library.tracks:
            return jsonify({"error": "No such song"}), 400

        if uri:
            spotify.show(library.tracks[uri])
        if "play" in given:
            if given["play"] == "last" and uri:
                library.plays.append((int(library.now), library.tracks[uri]))
            spotify.set_play(given["play"])
        if "theme" in given:
            settings_store.put("theme", given["theme"])
        if "notify" in given:
            set_notifications(wanted)
        if "spotify" in given:
            connection.state = given["spotify"]
        now_playing._last_played = None  # remembered for five minutes otherwise
        return redirect(url_for("demo")) if request.method == "POST" else jsonify(state())

    @page("/demo/finish-song", methods=["POST"])
    def demo_finish_song():
        spotify.finish_song()
        return redirect(url_for("demo"))

    @page("/demo/reset", methods=["POST"])
    def demo_reset():
        """Starts the server again, which is what clears everything,
        including what the app remembers in memory."""

        def restart():
            if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
                os._exit(3)  # the reloader's signal to start it again
            os.closerange(3, 1024)  # or the old server still holds the port
            os.execv(sys.executable, [sys.executable, *sys.argv])

        threading.Timer(0.3, restart).start()
        return render_template_string(_RESTARTING, started=library.now)
