"""The test server: the real app, running on made-up music.

    .venv/bin/python demo/serve.py [--port 8889]

Everything the app does works, including changing playlists, but it can't
reach your Spotify, your Last.fm or your data files: Spotify is
fake_spotify.py, Last.fm is fake_lastfm.py, the app's files go in a temporary
folder, and connections to anywhere else are blocked. Each start begins again
with the same music. /demo changes what's playing and what goes wrong.
"""

from __future__ import annotations

import argparse
import errno
import logging
import os
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

HOST = "127.0.0.1"
DEFAULT_PORT = 8889
_SETTING_PREFIXES = ("SPOTIFY_", "LASTFM_", "CASCADE_", "SNAPSHOT_", "DEFAULT_", "RAILWAY_", "SECRET_KEY")


def data_dir(port: int) -> Path:
    return Path(tempfile.gettempdir()).resolve() / f"rotation-demo-{port}"


def _isolate(port: int) -> None:
    """Has to come before any of the app is imported: its modules work out
    their file paths, and read .env, as they're imported."""
    folder = data_dir(port)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(mode=0o700)

    import dotenv

    dotenv.load_dotenv = lambda *args, **kwargs: False
    for name in list(os.environ):
        if name.startswith(_SETTING_PREFIXES):
            del os.environ[name]
    os.environ.update(
        RAILWAY_VOLUME_MOUNT_PATH=str(folder),
        SPOTIFY_CLIENT_ID="demo",
        SPOTIFY_CLIENT_SECRET="demo",
        SPOTIFY_REDIRECT_URI=f"http://{HOST}:{port}/callback",
        SPOTIFY_OWNER_ID="demoowner",  # library.ME
        LASTFM_API_KEY="demo",
        LASTFM_USERNAME="rotation-test-server",
    )


def _block_network(port: int) -> None:
    """Only this server can be connected to, for the covers it draws."""

    def check(address) -> None:
        if not (isinstance(address, tuple) and address[0] in (HOST, "localhost") and address[1] == port):
            logging.getLogger("demo").error("blocked a connection to %s", address)
            raise OSError(errno.ENETUNREACH, f"The test server can't connect to {address}")

    real_connect, real_connect_ex, real_lookup = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def connect(self, address):
        check(address)
        return real_connect(self, address)

    def connect_ex(self, address):
        check(address)
        return real_connect_ex(self, address)

    def getaddrinfo(host, port, *args, **kwargs):
        check((host, int(port or 0)))
        return real_lookup(host, port, *args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = getaddrinfo


def _seed(app_module, library, track_dict) -> None:
    """Saves what the app would have built up by now."""
    import core.settings_store as settings_store
    import core.tool_defaults as tool_defaults
    import lastfm.scrobble_history as scrobble_history
    import playlists.playlist_cache as playlist_cache
    import playlists.snapshots as snapshots
    import playlists.song_facts as song_facts
    from datetime import datetime, timedelta, timezone
    from library import TIERS

    def pick(*names: str) -> list[dict]:
        return [{"id": library.playlist_named(n)["id"], "name": n} for n in names]

    everything, this_year, late_night, running, new_finds = pick(
        "Everything", library.years[0], "Late Night", "Running", "New Finds"
    )
    recent = {"field": "release_year", "operator": "is", "value": library.years[1], "value2": None}
    defaults = {
        "liked_songs_sync": {"id1": everything["id"], "name1": everything["name"], "id2": this_year["id"], "name2": this_year["name"]},
        "duplicates": [late_night, running, everything],
        "playlist_filter": {
            "sources": [everything], "criteria": [recent], "destMode": "existing",
            "destPlaylistId": new_finds["id"], "destPlaylistName": new_finds["name"], "destNewName": None,
        },
        "playlist_cleanup": {
            "playlistId": running["id"], "playlistName": running["name"],
            "field": "added_date", "operator": "older_than", "value": "4", "value2": "weeks",
        },
        "playlist_diff": {"sources": [late_night, running], "targets": [everything]},
        "playlist_prepend": {
            "sourceId": new_finds["id"], "sourceName": new_finds["name"],
            "destinationId": everything["id"], "destinationName": everything["name"],
        },
        "playlist_search": {"sources": [everything], "criteria": [recent], "excludes": []},
        "album_swap": [everything, this_year],
        "cascade": ["playlist_diff", "duplicates", "sync"],
        "ranking_check": pick(*TIERS),
    }
    missing = set(tool_defaults.TOOL_ENV_VARS) - set(defaults)
    if missing:
        raise RuntimeError(f"demo/serve.py has no default for: {', '.join(sorted(missing))}")
    for tool, value in defaults.items():
        settings_store.put(f"default:{tool}", tool_defaults.validate(tool, value))
    settings_store.put(
        "year_playlists", [{"year": int(p["name"]), **p} for p in pick(*library.years)]
    )

    scrobble_history.sync()

    # The homepage only says where a song is from copies of playlists it has.
    playlist_cache.get_playlists(app_module.get_authenticated_client(), list(library.playlists))

    # A month of snapshots, so there's something to compare and roll back to.
    now = datetime.now(timezone.utc)
    for playlist in library.playlists.values():
        tracks = [track_dict(e["track"], e["added_at"]) for e in playlist["entries"]]
        if playlist["name"] in ("Everything", "Late Night", "Running"):
            extra = [track_dict(t, None) for t in library._own[100:103]]
            snapshots.record(playlist["id"], playlist["name"], extra + tracks[2:12][::-1] + tracks[12:], "daily", now - timedelta(days=30))
            snapshots.record(playlist["id"], playlist["name"], tracks[:-2] + extra[:1], "daily", now - timedelta(days=7))
        snapshots.record(playlist["id"], playlist["name"], tracks, "daily", now - timedelta(days=1))

    first, second = (e["track"] for e in library.playlist_named("Everything")["entries"][:2])
    song_facts.add([
        (first["name"], first["artists"][0]["name"], [
            "Recorded in one take, in a kitchen.",
            "The drummer had never heard the song before the recording started, which is why the second verse is half a beat late every time.",
        ]),
        (second["name"], second["artists"][0]["name"], ["Written on the back of a train ticket."]),
    ])


def build(port: int):
    """The app, ready to serve."""
    _isolate(port)
    _block_network(port)

    import core.cascade_scheduler
    import core.listen_through_scheduler
    import core.snapshot_scheduler
    import lastfm.lastfm_client as lastfm_client
    import lastfm.scrobble_fixes as scrobble_fixes
    import lastfm.scrobble_history as scrobble_history
    import listen_through.swaps as swaps
    import listen_through.transitions as transitions
    import listenbrainz.listenbrainz_client as listenbrainz_client
    import spotify.spotify_client as spotify_client
    from core.paths import DATA_DIR
    from playlists.playlist_cache import track_dict
    from spotify.rate_limit import INTERACTIVE_MAX_WAIT, throttled

    import controls
    from fake_lastfm import FakeLastfm
    from fake_spotify import Connection, FakeSpotify
    from library import Library

    if DATA_DIR != data_dir(port):
        raise RuntimeError("The app was imported before its data folder was moved")

    library = Library(f"http://{HOST}:{port}", time.time())
    spotify = FakeSpotify(library)
    connection = Connection(spotify)
    lastfm = FakeLastfm(library)

    def get_authenticated_client(long_running=False, cancel_check=None):
        return throttled(connection, cancel_check, **({} if long_running else {"max_wait": INTERACTIVE_MAX_WAIT}))

    # Before app.py imports it by name, as the schedulers already have.
    spotify_client.get_authenticated_client = get_authenticated_client
    lastfm_client._get = lastfm.fake_get
    listenbrainz_client.get_similar_artists = lastfm.listenbrainz_similar
    for scheduler in (core.cascade_scheduler, core.listen_through_scheduler, core.snapshot_scheduler):
        scheduler.get_authenticated_client = get_authenticated_client
        scheduler.start_scheduler = lambda *args, **kwargs: None
    # There's no one to be polite to.
    scrobble_history._REQUEST_DELAY_SECONDS = 0
    scrobble_fixes.SPOTIFY_CALL_INTERVAL = swaps.SEARCH_INTERVAL = transitions.ALBUM_TRACKS_INTERVAL = 0

    import app as app_module

    app = app_module.app
    app.debug = True
    # Cookies are shared between ports, so with the usual name this would log
    # the browser out of the real app.
    app.config["SESSION_COOKIE_NAME"] = "rotation_demo_session"
    _seed(app_module, library, track_dict)
    controls.add_to(app_module, library, spotify, connection)
    return app


def _port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the app on made-up music.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-reload", action="store_true", help="don't restart when the code changes")
    args = parser.parse_args()

    # Starting a server looks up this computer's own name, which can take half a minute.
    socket.getfqdn = lambda name="": name or "localhost"

    from werkzeug.serving import is_running_from_reloader, run_simple

    # The reloader runs this file twice: once to watch, once to serve.
    serving = args.no_reload or is_running_from_reloader()
    # Checked before the data folder, which another server could be using, is emptied.
    if not is_running_from_reloader() and not _port_is_free(args.port):
        sys.exit(f"Port {args.port} is in use. Is the test server already running? Pick another with --port.")
    app = build(args.port) if serving else lambda environ, start_response: []
    if serving:
        print(f"Test server: http://{HOST}:{args.port} (controls at /demo)", flush=True)
    run_simple(HOST, args.port, app, threaded=True, use_reloader=not args.no_reload, use_debugger=True)


if __name__ == "__main__":
    main()
