"""The theme chosen in Settings, and what it does to every page."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import app as app_module
import core.settings_store as settings_store

REPO = Path(__file__).resolve().parent.parent
FORM = {"cascade_auto_hour": "5", "snapshot_hour": "4", "full_screen_layout": "side"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app_module, "SPOTIFY_OWNER_ID", "owner")
    client = app_module.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "owner"
    return client


def _page(client) -> tuple[str, str, str]:
    """The settings page's color-scheme, when dark.css is used, and the theme picked."""
    html = client.get("/settings").get_data(as_text=True)
    return (
        re.search(r'<meta name="color-scheme" content="([^"]*)"', html)[1],
        re.search(r'dark\.css" media="([^"]*)"', html)[1],
        re.search(r'name="theme" value="(\w+)" checked', html)[1],
    )


SYSTEM = ("light dark", "(prefers-color-scheme: dark)", "system")


def test_follows_the_system_until_one_is_chosen(client):
    assert _page(client) == SYSTEM


@pytest.mark.parametrize(
    "theme, expected",
    [("light", ("light", "not all", "light")), ("dark", ("dark", "all", "dark")), ("system", SYSTEM), ("cover", ("light dark", "all", "cover"))],
)
def test_saving_a_theme(client, theme, expected):
    assert client.post("/settings", data={**FORM, "theme": theme}).status_code == 302
    assert settings_store.get("theme") == theme
    assert _page(client) == expected


def test_only_the_cover_theme_loads_its_script(client):
    for theme in app_module.THEMES:
        settings_store.put("theme", theme)
        html = client.get("/settings").get_data(as_text=True)
        assert ("cover_theme.js" in html) == (theme == "cover")


@pytest.mark.parametrize("on, theme, scripts", [
    (True, "system", {"art_colours.js", "art_background.js"}),
    (False, "system", set()),
    (False, "cover", {"art_colours.js"}),  # still needed to tell light covers from dark
])
def test_the_homepage_only_loads_the_cover_scripts_it_needs(client, monkeypatch, on, theme, scripts):
    monkeypatch.setattr(app_module, "_credentials_configured", lambda: True)
    monkeypatch.setattr(app_module, "get_authenticated_client", lambda *args, **kwargs: object())
    settings_store.put("cover_background", on)
    settings_store.put("theme", theme)
    html = client.get("/").get_data(as_text=True)
    assert set(re.findall(r"/static/(art_\w+\.js)", html)) == scripts
    assert ('class="cover-glow"' in html) == on
    assert ("follow_mouse.js" in html) == on
    assert 'class="sheet"' not in html


def test_every_other_page_has_the_cover_background_too(client):
    for on in (True, False):
        settings_store.put("cover_background", on)
        html = client.get("/song-facts").get_data(as_text=True)
        scripts = re.findall(r"/static/((?:art|cover)_\w+\.js)", html)
        assert scripts == (["art_colours.js", "art_background.js", "cover_background.js"] if on else [])
        assert ('class="cover-glow"' in html) == on
        assert 'class="sheet"' in html  # so that its text is readable on it
        assert "current_song.js" in html  # which changes it with the song
        assert "now_playing.js" not in html


def test_settings_shows_every_background(client):
    html = client.get("/settings").get_data(as_text=True)
    shown = re.findall(r'class="pic art".*?samples/(\w+)\.svg', html, re.DOTALL)
    assert shown == ["waves", "blocks", "glass", "glow"]
    for name in shown:
        assert (REPO / "static" / "samples" / f"{name}.svg").exists()


def test_backgrounds_match_the_ones_that_can_be_drawn():
    script = (REPO / "static" / "art_background.js").read_text()
    assert re.search(r"const KINDS = \{ (.*?) \};", script)[1].split(", ") == [name for name in app_module.BACKGROUNDS if name != "glow"]


def test_every_moving_part_has_its_animation():
    script = (REPO / "static" / "art_background.js").read_text()
    css = (REPO / "static" / "full_screen.css").read_text()
    moving = re.search(r"const MOVING = \{ (.*?) \};", script)[1]
    assert re.findall(r"(\w+): moving", moving) == [name for name in app_module.BACKGROUNDS if name != "glow"]
    used = set(re.findall(r'part\(\s*"(fs-\w+)"', script)) - {"fs-rib"} | {f"fs-float-{i}" for i in (1, 2, 3)}
    assert used == {"fs-bob", "fs-roll", "fs-slide", "fs-drift", "fs-float-1", "fs-float-2", "fs-float-3"}
    for name in used:
        assert f".{name} {{" in css and f"@keyframes {name} {{" in css


def test_moving_parts_have_no_browser_blurs():
    """They froze a high-resolution screen as it opened. See picture() in the script."""
    script = (REPO / "static" / "art_background.js").read_text()
    moving = script[script.index("function movingWaves"):script.index("const MOVING")]
    assert "blur(" not in moving.replace("blurred(", "") and "feGaussianBlur" not in script


def test_an_unknown_theme_is_not_saved(client):
    response = client.post("/settings", data={**FORM, "theme": "purple"})
    assert "Pick a theme." in response.get_data(as_text=True)
    assert settings_store.get("theme") is None


def test_an_unknown_stored_theme_follows_the_system(client):
    settings_store.put("theme", "purple")
    assert _page(client) == SYSTEM


def test_dark_styles_all_follow_the_setting():
    """A prefers-color-scheme rule would ignore the chosen theme."""
    files = [*REPO.glob("templates/*.html"), *REPO.glob("static/*.css")]
    assert [f.name for f in files if "prefers-color-scheme" in f.read_text()] == []


@pytest.mark.parametrize("on", [True, False])
def test_settings_can_preview_the_colours_either_way(client, on):
    settings_store.put("cover_background", on)
    settings_store.put("theme", "dark")
    html = client.get("/settings").get_data(as_text=True)
    assert f'data-theme="dark" data-colours="{"on" if on else "off"}"' in html
    for script in ("art_colours.js", "art_background.js", "cover_background.js"):
        assert html.count(script) == 1


def test_settings_has_how_each_theme_looks(client):
    html = client.get("/settings").get_data(as_text=True)
    for name, option in app_module.THEMES.items():
        assert f'data-media="{option["dark_media"]}" data-scheme="{option["color_scheme"]}" name="theme" value="{name}"' in html
