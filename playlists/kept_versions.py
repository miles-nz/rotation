from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone

from core.paths import DATA_DIR

logger = logging.getLogger(__name__)

# Tracks Album Swap was told to keep: a different version of the song from
# the album cut, despite the matching title. Keyed by track uri, so one mark
# covers that track in every playlist and against every album. Doesn't
# expire. On disk so it survives redeploys.
KEPT_VERSIONS_PATH = DATA_DIR / "kept_versions.json"

_lock = threading.Lock()


def _read() -> dict[str, dict]:
    if not KEPT_VERSIONS_PATH.exists():
        return {}
    try:
        return json.loads(KEPT_VERSIONS_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("kept versions file unreadable, starting fresh", exc_info=True)
        return {}


def _save(kept: dict[str, dict]) -> None:
    KEPT_VERSIONS_PATH.write_text(json.dumps(kept))


def keep(swap: dict) -> None:
    """Keeps the playlist's current version of a playlist_swap.find_swaps()
    entry."""
    track = swap["single"]
    with _lock:
        kept = _read()
        kept[track["uri"]] = {
            "uri": track["uri"],
            "name": track["name"],
            "artists": track["artists"],
            "release_name": (swap.get("from_release") or {}).get("name") or "",
            "kept_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        _save(kept)
    logger.info("album swap: keeping this version of '%s' from now on", track["name"])


def unkeep(uri: str) -> None:
    with _lock:
        kept = _read()
        if kept.pop(uri, None) is not None:
            _save(kept)


def uris() -> set[str]:
    with _lock:
        return set(_read())


def list_active() -> list[dict]:
    """Every kept track, most recent first."""
    with _lock:
        kept = _read()
    return sorted(kept.values(), key=lambda k: k["kept_at"], reverse=True)
