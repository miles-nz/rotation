"""The made-up music the test server runs on: artists, albums, songs,
playlists and two years of plays, in the shapes Spotify's API uses.

Everything comes from a fixed seed, so it's the same on every start, except
that dates are counted back from today. Some of it is there for a tool to
find; those cases are commented where they're made.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone

from covers import NAMED

ME = "demoowner"
SOMEONE_ELSE = "demofriend"
DAYS_OF_PLAYS = 760
DAY = 24 * 60 * 60

TIERS = ["Tier 1 - Best", "Tier 2 - Great", "Tier 3 - Good", "Tier 4 - Fine"]
LONG_NAME = "A playlist with a very long name that has to wrap or be cut off somewhere, however wide the page is"

_ADJECTIVES = (
    "Paper Silver Hollow Distant Velvet Quiet Broken Golden Electric Crooked Northern Burning Gentle Painted "
    "Borrowed Midnight Plastic Frozen Restless Faded Secret Lonely Wooden Crystal"
).split()
_NOUNS = (
    "Lanterns Rivers Engines Gardens Signals Harbours Mirrors Satellites Orchards Ladders Islands Shadows Letters "
    "Windows Magnets Feathers Tunnels Parades Compasses Sparrows Kingdoms Balloons Glaciers Radios"
).split()
_VERBS = "Leaving Chasing Finding Holding Losing Counting Waiting Following Building Forgetting".split()
_PLACES = "Home Tomorrow Winter California Nowhere You Sunday Marble Arch Daylight the Coast".split()
_GENRES = [
    ["indie rock", "alternative"], ["dream pop", "shoegaze"], ["electronic", "ambient"], ["hip hop", "jazz rap"],
    ["folk", "singer-songwriter"], ["pop", "dance pop"], ["soul", "r&b"], ["punk", "garage rock"],
]
# Names that catch out code which splits on commas, drops accents or assumes
# Latin letters or short names.
_ARTISTS = [
    "Marlow, The Inventor", "Élan Vörst", "夜の電車", "The & And", "AB/CD", "M!ND",
    "The Extraordinarily Long-Winded Orchestra of Lower Wexcombe and District",
]
_AWKWARD_TITLES = [
    "A Rather Long Song Title That Has to Wrap Somewhere, However Big the Screen Is - Extended Mix",
    "I", "99%", "“Quoted” & <b>Marked Up</b>", "Ünïcödé Nights", "(Brackets) [Everywhere]",
]


def _id(kind: str, n: int) -> str:
    """Like a real Spotify id: 22 letters and numbers."""
    return f"demo{kind}{n:0{18 - len(kind)}d}"


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Library:
    def __init__(self, base_url: str, now: float):
        self.base_url = base_url
        self.now = now
        self.today: date = datetime.fromtimestamp(now).date()
        self.rng = random.Random(20)
        self.artists: dict[str, dict] = {}
        self.albums: dict[str, dict] = {}
        self.album_tracks: dict[str, list[dict]] = {}
        self.tracks: dict[str, dict] = {}
        self.playlists: dict[str, dict] = {}
        self.liked: list[dict] = []  # newest first, as Spotify has them
        self.plays: list[tuple[int, dict]] = []  # oldest first
        self.new_artists: list[dict] = []  # not in the library: for Find More Like This
        self._titles: set[str] = set()
        self._changes = 0

        self._make_music()
        self._make_playlists()
        self._make_plays()

    # --- Music ---

    def _days_ago(self, days: int) -> str:
        return (self.today - timedelta(days=days)).isoformat()

    def _title(self) -> str:
        while True:
            a, n, v, p = (self.rng.choice(words) for words in (_ADJECTIVES, _NOUNS, _VERBS, _PLACES))
            title = self.rng.choice([f"{a} {n}", f"{v} {p}", n, f"{v} {n}", f"{a} {n} ({v} {p})"])
            if title not in self._titles:
                self._titles.add(title)
                return title

    def _artist(self, name: str) -> dict:
        n = len(self.artists) + 1
        artist = {
            "id": _id("artist", n), "uri": f"spotify:artist:{_id('artist', n)}", "type": "artist", "name": name,
            "genres": _GENRES[n % len(_GENRES)], "popularity": self.rng.randint(20, 85),
            "followers": {"total": self.rng.randint(500, 900_000)}, "images": self._images(f"artist{n}"),
        }
        self.artists[artist["id"]] = artist
        return artist

    def _images(self, cover: str | None) -> list[dict]:
        if cover is None:
            return []
        return [{"url": f"{self.base_url}/demo/cover/{cover}/{size}.png", "width": size, "height": size} for size in (640, 300, 64)]

    def _album(
        self, artist: dict, name: str, titles: list[str], released: str, kind: str = "album",
        cover: str | None = "", lengths: list[int] | None = None, guests: dict[int, dict] | None = None,
    ) -> dict:
        n = len(self.albums) + 1
        if cover == "":
            cover = f"album{n}"
        brief = {k: artist[k] for k in ("id", "uri", "name", "type")}
        album = {
            "id": _id("album", n), "uri": f"spotify:album:{_id('album', n)}", "type": "album", "name": name,
            "album_type": kind, "total_tracks": len(titles), "release_date": released, "release_date_precision": "day",
            "artists": [brief], "images": self._images(cover), "popularity": self.rng.randint(10, 90),
        }
        self.albums[album["id"]] = album
        self.album_tracks[album["id"]] = []
        for i, title in enumerate(titles):
            guest = (guests or {}).get(i)
            track_id = _id("track", len(self.tracks) + 1)
            track = {
                "id": track_id, "uri": f"spotify:track:{track_id}", "type": "track", "name": title,
                "artists": [brief] + ([{k: guest[k] for k in brief}] if guest else []), "album": album,
                "duration_ms": lengths[i] if lengths else self.rng.randint(95, 420) * 1000,
                "disc_number": 1, "track_number": i + 1, "explicit": self.rng.random() < 0.15,
                "popularity": self.rng.randint(0, 90), "is_local": False, "is_playable": True,
            }
            self.tracks[track["uri"]] = track
            self.album_tracks[album["id"]].append(track)
        return album

    def _make_music(self) -> None:
        names = list(_ARTISTS)
        while len(names) < 40:
            a, n = self.rng.choice(_ADJECTIVES), self.rng.choice(_NOUNS)
            name = self.rng.choice([f"The {a} {n}", f"{a} {n}", f"{a}{n[:-1].lower()}"])
            if name not in names:
                names.append(name)
        artists = [self._artist(name) for name in names]

        covers = list(NAMED)
        awkward = list(_AWKWARD_TITLES)
        self.singles: list[tuple[dict, dict]] = []  # (the single's track, the same song on the album)
        for i in range(60):
            artist = artists[i % 40]
            titles = [self._title() for _ in range(self.rng.choice([4, 5, 5, 6]))]
            guests = {}
            if awkward and i % 3 == 0:
                titles[1] = awkward.pop(0)
            if i % 7 == 0:  # the title repeats a guest who's also credited
                guests[2] = artists[(i + 5) % 40]
                titles[2] += f" (feat. {guests[2]['name']})"
            # A third of them from the last two years, the rest going back to the 1970s.
            days = self.rng.randint(20, 700) if i % 3 == 1 else self.rng.randint(800, 19_000)
            cover = covers.pop(0) if covers else None if i in (30, 31) else ""
            album = self._album(artist, self._title(), titles, self._days_ago(days), cover=cover, guests=guests)

            # Singles that came out before their album, for Album Swap, Scrobble
            # Fixes and Duplicate Finder.
            if i % 3 == 1:
                song = self.album_tracks[album["id"]][0]
                single = self._album(
                    artist, song["name"], [song["name"]], self._days_ago(days + 90), "single", lengths=[song["duration_ms"]]
                )
                self.singles.append((self.album_tracks[single["id"]][0], song))
            # Later editions with everything on the original and more.
            if i in (4, 9):
                self._album(
                    artist, f"{album['name']} (Deluxe Edition)", [*titles, self._title(), self._title()],
                    self._days_ago(max(days - 60, 5)), lengths=[*(t["duration_ms"] for t in self.album_tracks[album["id"]]), 180_000, 240_000],
                )
        self._own = [t for t in self.tracks.values() if t["album"]["album_type"] == "album" and "Deluxe" not in t["album"]["name"]]

        for i in range(8):
            artist = self._artist(f"{self.rng.choice(_VERBS)} {self.rng.choice(_NOUNS)} {i + 1}")
            self.new_artists.append(artist)
            self._album(artist, self._title(), [self._title() for _ in range(6)], self._days_ago(self.rng.randint(15, 300)))

        self.local = [
            {
                "uri": f"spotify:local:{artist.replace(' ', '+')}:Home+Recordings:{title.replace(' ', '+')}:{200 + i}",
                "id": None, "type": "track", "name": title, "artists": [{"id": None, "name": artist, "uri": None, "type": "artist"}],
                "album": {"id": None, "name": "Home Recordings", "album_type": None, "images": [], "artists": [], "release_date": None},
                "duration_ms": (200 + i) * 1000, "disc_number": 0, "track_number": 0, "explicit": False, "popularity": 0, "is_local": True,
            }
            # One that's also on Spotify (Listen Through offers a swap), one that isn't.
            for i, (artist, title) in enumerate([(self._own[40]["artists"][0]["name"], self._own[40]["name"]), ("My Cousin's Band", "Garage Demo")])
        ]
        self.local[0]["duration_ms"] = self._own[40]["duration_ms"]
        for track in self.local:
            self.tracks[track["uri"]] = track

    # --- Playlists ---

    def new_snapshot_id(self) -> str:
        self._changes += 1
        return f"demosnapshot{self._changes}"

    def add_playlist(self, name: str, tracks: list[dict], owner: str = ME, description: str = "", public: bool = False) -> dict:
        playlist_id = _id("playlist", len(self.playlists) + 1)
        start = self.now - len(tracks) * DAY * 2 - 3600
        playlist = {
            "id": playlist_id, "name": name, "owner": owner, "description": description, "public": public,
            "snapshot_id": self.new_snapshot_id(),
            "entries": [{"added_at": _iso(start + i * DAY * 2), "track": t} for i, t in enumerate(tracks)],
        }
        self.playlists[playlist_id] = playlist
        return playlist

    def playlist_named(self, name: str) -> dict:
        return next(p for p in self.playlists.values() if p["name"] == name)

    def _make_playlists(self) -> None:
        own, rng = self._own, self.rng
        newest_first = sorted(own, key=lambda t: t["album"]["release_date"], reverse=True)
        year = self.today.year
        self.years = [str(year), str(year - 1), str(year - 2)]
        singles = [single for single, _ in self.singles]
        doubles = [song for _, song in self.singles]

        everything = [t for t in own if rng.random() < 0.85]
        # The same recording twice (single and album), and one song in it twice.
        everything += singles[:5] + [t for t in doubles[:5] if t not in everything] + [everything[0]]
        rng.shuffle(everything)

        tiers = {name: [] for name in TIERS}
        for i, track in enumerate(rng.sample(own, 120)):
            tiers[TIERS[min(3, i // 20)]].append(track)
        tiers[TIERS[2]].append(tiers[TIERS[0]][0])  # wrongly in two tiers

        late_night = rng.sample(own, 24)
        # In another playlist too, for Duplicate Finder.
        running = rng.sample([t for t in own if t not in late_night], 20) + late_night[:3]
        new_finds = [t for t in newest_first if t not in everything][:12] + singles[5:8]

        self.add_playlist("Everything", everything)
        # Ranked by hand, so not in any order the app could work out.
        for i, name in enumerate(self.years):
            group = newest_first[i * 30 : i * 30 + 30] + singles[8 + i * 2 : 10 + i * 2]
            rng.shuffle(group)
            self.add_playlist(name, group)
        for name in TIERS:
            self.add_playlist(name, tiers[name])
        self.add_playlist("New Finds", new_finds)
        self.add_playlist("Late Night", late_night)
        self.add_playlist("Running", running)
        self.add_playlist("Road Trip", rng.sample(own, 15) + self.local)
        self.add_playlist(LONG_NAME, rng.sample(own, 6))
        self.add_playlist("Empty", [])
        self.add_playlist("A Friend's Mix", rng.sample(own, 10), owner=SOMEONE_ELSE)

        # Liked Songs is meant to copy Everything and this year's list. A few
        # are missing and a few shouldn't be there, for Liked Songs Sync.
        wanted = list({t["uri"]: t for t in everything + [e["track"] for e in self.playlist_named(self.years[0])["entries"]]}.values())
        extra = [t for t in own if t not in wanted][:4]
        self.liked = [{"added_at": _iso(self.now - i * DAY / 3), "track": t} for i, t in enumerate(wanted[6:] + extra)]

    # --- Plays ---

    def _make_plays(self) -> None:
        rng = self.rng
        replaced = {song["uri"]: single for single, song in self.singles}
        artist_start = {a: rng.randint(-200, DAYS_OF_PLAYS - 120) for a in self.artists}
        songs = []
        for i, track in enumerate(self._own):
            # Each artist has a spell of being played most, for the visuals.
            start = artist_start[track["artists"][0]["id"]]
            weight = rng.choice([1, 1, 2, 3, 6, 12])
            if i % 25 == 0:  # played a lot, then not for over a year: Forgotten Favourites
                songs.append((track, 30, -1, DAYS_OF_PLAYS - 420))
            else:
                songs.append((track, weight, start, start + rng.randint(150, 400)))

        midnight = int(datetime.combine(self.today, datetime.min.time()).timestamp())
        for day in range(DAYS_OF_PLAYS):
            day_start = midnight - (DAYS_OF_PLAYS - 1 - day) * DAY
            day_text = (self.today - timedelta(days=DAYS_OF_PLAYS - 1 - day)).isoformat()
            out = [s for s in songs if s[0]["album"]["release_date"] <= day_text or s[0]["uri"] in replaced]
            weights = [
                (0 if day > end and start < 0 and weight == 30 else weight * (8 if start <= day <= end else 1))
                for _, weight, start, end in out
            ]
            for track, *_ in rng.choices(out, weights, k=rng.randint(5, 14)):
                single = replaced.get(track["uri"])
                # A song is played as the single until its album is out.
                if single and track["album"]["release_date"] > day_text:
                    if single["album"]["release_date"] > day_text:
                        continue
                    track = single
                when = day_start + int(rng.triangular(7, 24, 18) * 3600) - 1
                if when < self.now - 600:
                    self.plays.append((when, track))
        self.plays.sort(key=lambda play: play[0])
