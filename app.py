from __future__ import annotations

import logging
import os
import secrets
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask

import core.cascade_scheduler as cascade_scheduler
import core.listen_through_scheduler as listen_through_scheduler
import core.snapshot_scheduler as snapshot_scheduler
from core.paths import DATA_DIR
from routes import BLUEPRINTS
from spotify.rate_limit import RateLimitedTooLong
from web.defaults import copy_env_settings_into_store, default_cascade_steps
from web.errors import spotify_rate_limited
from web.jobs import HISTORY_NOTE
from web.login_check import require_owner_session
from web.navigation import back_button, navigation, theme_for_templates
from web.times import format_duration

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

copy_env_settings_into_store()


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


app = Flask(__name__)
app.secret_key = _load_secret_key()
app.config.update(
    # Lax keeps the cookie off cross-site POSTs, so another site can't
    # submit forms here as you, while still sending it on Spotify's
    # redirect back to /callback.
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SPOTIFY_REDIRECT_URI", "").startswith("https://"),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

app.jinja_env.globals["history_note"] = HISTORY_NOTE
app.add_template_filter(format_duration, "duration")
app.context_processor(back_button)
app.context_processor(navigation)
app.context_processor(theme_for_templates)
app.before_request(require_owner_session)
app.register_error_handler(RateLimitedTooLong, spotify_rate_limited)

for blueprint in BLUEPRINTS:
    app.register_blueprint(blueprint)

# Gunicorn imports this file as the "app" module (not "__main__"), so it
# always starts the scheduler here. Locally, `python app.py` runs this file
# as "__main__", and app.run(debug=True) below spawns Werkzeug's reloader,
# which re-executes the whole script in a child process with
# WERKZEUG_RUN_MAIN=true - only start the thread there, not in the parent
# watcher process, to avoid a duplicate scheduler.
if __name__ != "__main__" or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
    cascade_scheduler.start_scheduler(default_cascade_steps)
    snapshot_scheduler.start_scheduler()
    listen_through_scheduler.start_scheduler()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8888, debug=True, threaded=True)
