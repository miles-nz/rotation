"""Each tool's saved default: the playlists and settings its page starts with."""

from __future__ import annotations

import json
import logging
import os

import core.cascade_scheduler as cascade_scheduler
import core.settings_store as settings_store
import core.snapshot_scheduler as snapshot_scheduler
import core.tool_defaults as tool_defaults

logger = logging.getLogger(__name__)


def _parse_json_env(name: str):
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Invalid JSON in env var %s", name)
        return None


def stored_default(tool: str):
    """tool's default playlist selection: whatever was saved from its page
    (settings.json on the volume), else its old DEFAULT_* env var."""
    env_name = tool_defaults.TOOL_ENV_VARS[tool]
    return settings_store.get(f"default:{tool}", lambda: _parse_json_env(env_name))


def copy_env_settings_into_store() -> None:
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


def default_preferences(tool: str, sp):
    # No ownership check needed here: require_owner_session only lets the
    # owner's browser in, and only the owner's token is ever saved.
    if sp is None:
        return None
    return stored_default(tool)


def default_cascade_steps(sp):
    """The default Cascade's steps, each with its settings. A step saved as
    just its type (see tool_defaults._cascade_step) gets them from that
    tool's own default, and is skipped if there isn't one."""
    steps = []
    for step in default_preferences("cascade", sp) or []:
        if isinstance(step, dict):
            steps.append(step)
            continue
        tool = tool_defaults.CASCADE_STEP_TOOLS.get(step)
        settings = stored_default(tool) if tool else None
        if settings:
            steps.append(tool_defaults.cascade_step(step, settings))
    return steps or None
