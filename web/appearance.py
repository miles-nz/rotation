"""The theme, backgrounds and full-screen view, as chosen in Settings."""

from __future__ import annotations

import core.settings_store as settings_store


def cover_background() -> bool:
    """Whether every page's background takes its colours from the cover."""
    return settings_store.get("cover_background", lambda: True)


# The backgrounds a cover can have, by their names in static/art_background.js,
# and roughly which covers get each: choose() there has the rule itself.
BACKGROUNDS = {
    "waves": {"label": "Waves", "hint": "Few colours, different at the top and bottom"},
    "blocks": {"label": "Blocks", "hint": "Lots of colours, or big areas of flat colour"},
    "glass": {"label": "Glass", "hint": "Something colourful on a plain background"},
    "glow": {"label": "Glow", "hint": "Anything else, such as a few colours in many shades"},
}

# dark_media is the media query for the dark styles: dark.css and templates'
# dark_style blocks. cover_theme.js changes it for "cover", whose "all" makes the
# browser load dark.css before drawing the page, so it's ready either way.
THEMES = {
    "system": {"label": "System", "color_scheme": "light dark", "dark_media": "(prefers-color-scheme: dark)"},
    "light": {"label": "Light", "color_scheme": "light", "dark_media": "not all"},
    "dark": {"label": "Dark", "color_scheme": "dark", "dark_media": "all"},
    "cover": {"label": "Album cover", "color_scheme": "light dark", "dark_media": "all"},
}


def theme() -> dict:
    """The chosen one of THEMES, with its key as "name"."""
    name = settings_store.get("theme")
    if name not in THEMES:
        name = "system"
    return {"name": name, **THEMES[name]}


FULL_SCREEN_LAYOUTS = {"side": "Side by side", "edge": "Edge to edge"}


def full_screen_settings() -> dict:
    """How the homepage's full-screen view looks: its "layout", one of
    FULL_SCREEN_LAYOUTS, and whether it shows stats and "facts"."""
    layout = settings_store.get("full_screen_layout")
    return {
        "layout": layout if layout in FULL_SCREEN_LAYOUTS else "side",
        "facts": settings_store.get("full_screen_facts", lambda: True),
    }
