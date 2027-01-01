"""Last.fm and ListenBrainz's answers, worked out from the made-up library's
plays. fake_get stands in for lastfm_client._get, so the app still does its
own reading of each answer."""

from __future__ import annotations

from collections import Counter

from library import DAY, Library

_PERIOD_DAYS = {"7day": 7, "1month": 30, "3month": 90, "6month": 180, "12month": 365}


class FakeLastfm:
    def __init__(self, library: Library):
        self._library = library

    def fake_get(self, method: str, **params) -> dict:
        answer = getattr(self, "_" + method.replace(".", "_"), None)
        if answer is None:
            raise NotImplementedError(f"The test server's Last.fm has no {method} yet. Add it to demo/fake_lastfm.py.")
        return answer(**params)

    # --- Your plays ---

    def _user_getinfo(self, **_) -> dict:
        return {"user": {"name": "test", "playcount": str(len(self._library.plays))}}

    def _user_getrecenttracks(self, limit=200, page=1, to=None, **params) -> dict:
        start, end = int(params.get("from") or 0), int(to or 1 << 40)
        plays = [p for p in self._library.plays if start <= p[0] < end][::-1]
        return {
            "recenttracks": {
                "track": [
                    {
                        "artist": {"#text": t["artists"][0]["name"], "mbid": _mbid(t["artists"][0]["id"])},
                        "name": t["name"], "mbid": "", "album": {"#text": t["album"]["name"], "mbid": ""},
                        "image": [{"#text": i["url"]} for i in t["album"]["images"][::-1]], "date": {"uts": str(at)},
                    }
                    for at, t in plays[(page - 1) * limit : page * limit]
                ],
                "@attr": {"page": str(page), "totalPages": str(-(-len(plays) // limit))},
            }
        }

    def _top(self, key, period: str, limit: int, page: int) -> list[tuple[dict, tuple]]:
        since = self._library.now - _PERIOD_DAYS[period] * DAY if period in _PERIOD_DAYS else 0
        counts = Counter(key(t) for at, t in self._library.plays if at >= since)
        ranked = sorted(counts.items(), key=lambda c: (-c[1], c[0]))
        start = (page - 1) * limit
        return [
            ({"playcount": str(count), "@attr": {"rank": str(rank)}}, names)
            for rank, (names, count) in enumerate(ranked[start : start + limit], start + 1)
        ]

    def _user_gettoptracks(self, period="overall", limit=50, page=1, **_) -> dict:
        top = self._top(lambda t: (t["artists"][0]["name"], t["name"]), period, limit, page)
        return {"toptracks": {"track": [{**row, "artist": {"name": a}, "name": n} for row, (a, n) in top]}}

    def _user_gettopalbums(self, period="overall", limit=50, page=1, **_) -> dict:
        top = self._top(lambda t: (t["artists"][0]["name"], t["album"]["name"]), period, limit, page)
        return {"topalbums": {"album": [{**row, "artist": {"name": a}, "name": n} for row, (a, n) in top]}}

    def _user_gettopartists(self, period="overall", limit=50, page=1, **_) -> dict:
        top = self._top(lambda t: (t["artists"][0]["name"],), period, limit, page)
        return {"topartists": {"artist": [{**row, "name": a} for row, (a,) in top]}}

    def _track_getinfo(self, artist, track, **_) -> dict:
        wanted = (artist.casefold(), track.casefold())
        count = sum((t["artists"][0]["name"].casefold(), t["name"].casefold()) == wanted for _, t in self._library.plays)
        return {"track": {"name": track, "userplaycount": str(count)}}

    # --- About music ---

    def _artist(self, name: str) -> dict:
        found = next((a for a in self._library.artists.values() if a["name"].casefold() == name.casefold()), None)
        if found is None:
            # How lastfm_client._get reports Last.fm's own errors.
            raise RuntimeError("Last.fm API error 6: The artist you supplied could not be found")
        return found

    def _tags(self, artist: str) -> dict:
        return {"toptags": {"tag": [{"name": g, "count": 100 - i} for i, g in enumerate(self._artist(artist)["genres"])]}}

    def _track_gettoptags(self, artist, **_) -> dict:
        return self._tags(artist)

    _album_gettoptags = _artist_gettoptags = _track_gettoptags

    def similar(self, name: str) -> list[dict]:
        """New artists first, then ones already in the library."""
        artist = self._artist(name)
        known = [a for a in self._library.artists.values() if a["genres"] == artist["genres"]]
        return [a for a in [*self._library.new_artists, *known] if a["id"] != artist["id"]]

    def _artist_getsimilar(self, artist, limit=50, **_) -> dict:
        similar = list(dict.fromkeys(a["id"] for a in self.similar(artist)))[:limit]
        return {
            "similarartists": {
                "artist": [
                    {"name": self._library.artists[i]["name"], "mbid": _mbid(i), "match": str(round(1 - n * 0.04, 2))}
                    for n, i in enumerate(similar)
                ]
            }
        }

    def _artist_getinfo(self, artist, **_) -> dict:
        found = self._artist(artist)
        return {
            "artist": {
                "name": found["name"], "mbid": _mbid(found["id"]), "stats": {"listeners": str(found["followers"]["total"])},
                "tags": {"tag": [{"name": g} for g in found["genres"]]},
            }
        }

    def _artist_gettoptracks(self, artist, limit=50, **_) -> dict:
        found = self._artist(artist)
        names = [t["name"] for t in self._library.tracks.values() if t["artists"][0]["id"] == found["id"]]
        return {"toptracks": {"track": [{"name": n, "playcount": str(5000 - i * 50)} for i, n in enumerate(names[:limit])]}}

    # --- ListenBrainz ---

    def listenbrainz_similar(self, mbid: str, cancel_check=None) -> list[dict]:
        artist = next((a for a in self._library.artists.values() if _mbid(a["id"]) == mbid), None)
        if artist is None:
            return []
        return [{"name": a["name"], "mbid": _mbid(a["id"]), "score": 900.0 - i * 20} for i, a in enumerate(self.similar(artist["name"]))]


def _mbid(artist_id: str) -> str:
    return f"00000000-0000-4000-8000-{int(artist_id[-12:]):012d}"
