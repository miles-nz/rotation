from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Reading and writing the small JSON files that hold saved lists, so that an
# interrupted save, or a file that can't be read, never loses what was in one.
# Callers hold their own lock around a read and the write that follows it.


def _read_strict(path: Path, kind: type) -> Any:
    if not path.exists():
        return kind()
    data = json.loads(path.read_text())
    if not isinstance(data, kind):
        raise ValueError(f"{path.name} doesn't hold a {kind.__name__}")
    return data


def read(path: Path, kind: type) -> Any:
    """What's saved at path, a kind (dict or list). An empty one if there's no
    file, or if it can't be read."""
    try:
        return _read_strict(path, kind)
    except (ValueError, OSError):
        logger.warning("%s unreadable, treating it as empty", path.name, exc_info=True)
        return kind()


def write(path: Path, data: dict | list) -> None:
    """Saves data at path. Write-then-rename, so a crash or redeploy mid-write
    leaves the previous version in place. A file there that read() couldn't
    make sense of is kept under another name rather than replaced."""
    try:
        _read_strict(path, type(data))
    except (ValueError, OSError):
        bad = path.with_name(path.name + ".unreadable")
        logger.warning("%s unreadable, moving it to %s", path.name, bad.name)
        os.replace(path, bad)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)
