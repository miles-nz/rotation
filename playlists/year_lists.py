from __future__ import annotations

import re

import core.settings_store as settings_store
from core.local_year import current_year

# Your playlist for each year, ranked best to worst, linked on the Settings
# page: [{"year", "id", "name"}], newest first. The homepage says where a song
# is in them. Only linked playlists count: names aren't enough to go on, since a
# year can have several playlists that disagree.
KEY = "year_playlists"

FIRST_YEAR = 1900
_PLAYLIST_ID = re.compile(r"[A-Za-z0-9]{1,64}")


def linked() -> list[dict]:
    return settings_store.get(KEY) or []


def typed(years: list[str], ids: list[str], names: list[str]) -> list[dict]:
    """The Settings form's rows as they were filled in, without the blank ones."""
    rows = [{"year": y.strip(), "id": i, "name": n} for y, i, n in zip(years, ids, names)]
    return [row for row in rows if row["year"] or row["id"]]


def parse(rows: list[dict]) -> list[dict]:
    """typed()'s rows, checked and ready to save."""
    links: dict[int, dict] = {}
    for row in rows:
        if not row["id"]:
            raise ValueError(f"Pick a playlist for {row['year']}, or remove that row.")
        if not _PLAYLIST_ID.fullmatch(row["id"]):
            raise ValueError("Pick each yearly playlist from the list.")
        if not re.fullmatch(r"[0-9]{4}", row["year"]) or not FIRST_YEAR <= int(row["year"]) <= current_year() + 1:
            raise ValueError(f"Enter the year for {row['name'] or 'each yearly playlist'}, such as {current_year()}.")
        year = int(row["year"])
        if year in links:
            raise ValueError(f"{year} has two playlists. Each year can only have one.")
        links[year] = {"year": year, "id": row["id"], "name": row["name"] or str(year)}
    return [links[year] for year in sorted(links, reverse=True)]
