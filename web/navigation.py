"""What every page needs for its header and menu: the back button, the
notification count and the theme."""

from __future__ import annotations

from flask import current_app, request, url_for
from werkzeug.exceptions import HTTPException

import core.local_year as local_year
import core.notifications as notifications_module
from web.appearance import cover_background, theme
from web.login_check import lastfm_configured, owner_logged_in

# Pages that are one screen to the back button, which goes past all of them:
# the views of a running listen-through, and the listening charts.
_SHARED_SCREENS = {
    **dict.fromkeys(
        (
            "listen_through_views.songs",
            "listen_through_views.recent",
            "listen_through_views.days",
            "listen_through_views.albums",
            "listen_through_views.artists",
            "listen_through_views.order",
            "listen_through_views.outside",
            "listen_through_views.skipped",
        ),
        "listen_through_views",
    ),
    **dict.fromkeys(
        ("listening_visuals.listening_shape", "listening_visuals.artist_river", "listening_visuals.colour_month"),
        "listening_visuals.page",
    ),
}


def _screen(endpoint: str | None) -> str | None:
    return _SHARED_SCREENS.get(endpoint, endpoint)


def tool_url() -> str:
    """The page of the tool this page is part of, which is the first part of
    its address, or the homepage if this is that page."""
    path = "/" + request.path.split("/")[1]
    try:
        endpoint, _ = current_app.url_map.bind("").match(path, method="GET")
    except HTTPException:
        return url_for("home.page")
    return url_for("home.page") if _screen(endpoint) == _screen(request.endpoint) else path


def back_button():
    """For the back button (static/back.js). back_url is where it goes when
    there's no page before this one. Some pages give their own."""
    return {"back_url": tool_url(), "screen": _screen(request.endpoint)}


def navigation():
    """Whether base.html shows the Notifications and Menu buttons: only to the
    owner's browser, since every link in them needs it."""
    show_menu = owner_logged_in()
    return {
        "show_menu": show_menu,
        "notification_count": len(current_notifications()) if show_menu else 0,
        "new_year_utc_offset": local_year.saved_offset() if show_menu else None,
        "time_zone": local_year.chosen_zone() if show_menu else None,
        "browser_zone": local_year.browser_zone() if show_menu else None,
    }


def theme_for_templates():
    return {
        "theme": theme(),
        "cover_background": cover_background(),
    }


def current_notifications() -> list[dict]:
    return notifications_module.current(lastfm_ready=lastfm_configured())
