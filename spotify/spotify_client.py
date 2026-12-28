from __future__ import annotations

import os

from dotenv import load_dotenv
from spotipy import Spotify
from spotipy.cache_handler import CacheFileHandler, CacheHandler
from spotipy.oauth2 import SpotifyOAuth

from core.cancellation import CancelCheck
from core.paths import DATA_DIR
from spotify.rate_limit import INTERACTIVE_MAX_WAIT, throttled

load_dotenv()

SCOPES = " ".join(
    [
        "user-library-read",
        "user-library-modify",
        "playlist-read-private",
        "playlist-read-collaborative",
        "playlist-modify-public",
        "playlist-modify-private",
        # The homepage's playback buttons and Listen Through's "play this
        # join" button. Need Premium too.
        "user-modify-playback-state",
        # The homepage: what's playing now, and the last song played.
        "user-read-playback-state",
        "user-read-recently-played",
    ]
)

CACHE_PATH = str(DATA_DIR / ".cache")


def _client_id() -> str:
    return os.environ["SPOTIFY_CLIENT_ID"]


def _client_secret() -> str:
    return os.environ["SPOTIFY_CLIENT_SECRET"]


def _redirect_uri() -> str:
    return os.environ["SPOTIFY_REDIRECT_URI"]


def make_oauth(open_browser: bool = True, cache_handler: CacheHandler | None = None) -> SpotifyOAuth:
    """Build the OAuth manager. open_browser=True lets spotipy run its own
    one-off local server to catch the redirect (for standalone CLI scripts).
    Use open_browser=False inside the Flask app, which owns the redirect
    port itself and handles /callback manually. Pass a cache_handler (e.g.
    MemoryCacheHandler) to exchange a login code without touching the shared
    token file - the app's /callback does this so it can check whose
    account it is before saving anything.
    """
    return SpotifyOAuth(
        client_id=_client_id(),
        client_secret=_client_secret(),
        redirect_uri=_redirect_uri(),
        scope=SCOPES,
        cache_handler=cache_handler or CacheFileHandler(cache_path=CACHE_PATH),
        open_browser=open_browser,
    )


def save_token(token_info: dict) -> None:
    """Store token_info as the app's one shared token - the one every
    request and the background schedulers use via get_authenticated_client."""
    CacheFileHandler(cache_path=CACHE_PATH).save_token_to_cache(token_info)


def get_cli_spotify_client() -> Spotify:
    """For standalone scripts (e.g. list_playlists.py). Triggers the
    interactive browser login on first run, then reuses the cached token.
    """
    return Spotify(auth_manager=make_oauth(open_browser=True))


def _without_retry_after(sp: Spotify) -> Spotify:
    """spotipy's HTTP layer retries a 429 itself, sleeping for its Retry-After
    header with no upper limit (so a long Spotify cool-down freezes a job
    silently for hours) and then raising without the header. Stop that so the
    429 surfaces as a SpotifyException with its headers and
    spotify.rate_limit decides how long to wait."""
    for adapter in sp._session.adapters.values():
        retries = getattr(adapter, "max_retries", None)
        if retries is not None and hasattr(retries, "respect_retry_after_header"):
            retries.respect_retry_after_header = False
            retries.status_forcelist = tuple(c for c in (retries.status_forcelist or ()) if c != 429)
    return sp


def client_for_token(access_token: str) -> Spotify:
    """A client for a bare access token (e.g. one just exchanged at login),
    with the app's rate-limit handling."""
    return throttled(_without_retry_after(Spotify(auth=access_token)), None, max_wait=INTERACTIVE_MAX_WAIT)


def get_authenticated_client(long_running: bool = False, cancel_check: CancelCheck | None = None) -> Spotify | None:
    """For use inside the Flask app. Returns a client only if a valid
    (possibly refreshed) cached token covering all of SCOPES is available;
    otherwise None, so the caller can redirect the user to log in. Using
    validate_token (rather than just checking expiry) matters because it
    also rejects a cached token that predates a scope being added here -
    forcing a fresh login instead of failing later with a 403 from Spotify.
    """
    oauth = make_oauth(open_browser=False)
    token_info = oauth.validate_token(oauth.cache_handler.get_cached_token())
    if not token_info:
        return None
    if long_running:
        # For background jobs and schedulers: refreshes the token itself when
        # it expires mid-job (a plain access token lasts only an hour,
        # shorter than a big scan), and waits out a Spotify rate limit of a
        # few minutes (cancellable via cancel_check) instead of failing.
        return throttled(_without_retry_after(Spotify(auth_manager=oauth)), cancel_check)
    # For page loads: a short rate limit is waited out, a longer one raises
    # RateLimitedTooLong, which the app shows as a message.
    return throttled(
        _without_retry_after(Spotify(auth=token_info["access_token"])), cancel_check, max_wait=INTERACTIVE_MAX_WAIT
    )
