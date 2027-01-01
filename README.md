![rotation](static/wordmark.png)

# rotation

A small local web app for managing a Spotify library. The homepage shows the
song playing now and what the app knows about it: your plays, its tags, and which
playlists it's in. Everything else is in the **Menu**.

- [Homepage](docs/homepage.md) - the song page, notifications, time zone and
  full-screen view
- [Tools](docs/tools.md) - what each tool does, and how saved defaults work
- [Listen Through](docs/listen-through.md) - playing your library once, in one
  shuffled order
- [Listening history](docs/listening-history.md) - the local copy of your Last.fm
  scrobbles
- [Deploying to Railway](docs/deploying.md)

## Built around my playlists

I made this for my own library, so some of it assumes playlists organised the way
I like them:

- **A playlist for each year**, named after it (e.g. "2026") and ranked best to
  worst. The homepage shows a song's place in the ones you link in Settings,
  whatever they're called.
- **Ranking playlists**: a few playlists that sort songs by how much I like them,
  with each song in only one.
- **Liked Songs as a copy of two playlists**, rather than a list of its own.

If yours are organised differently, some tools won't be much use without changing
how you do things or changing the code. That's mainly Ranking Check, Liked Songs
Sync, and the ranking on the homepage. Playlist Overlap and Old Songs on Repeat
start from the current year, but you can pick something else.

Most of the rest, such as Duplicate Finder, Playlist Search, Playlist Reorder and
Snapshots, works with any playlists.

## Tools

Tools that change a playlist show you a preview first.

**Main**

- [Listen Through](docs/listen-through.md) - play your library once, in one
  shuffled order, keeping your place.
- [Cascade](docs/tools.md#cascade) - run several tools in a row, by hand or as a
  daily read-only scan.
- [Playlist Prepend](docs/tools.md#playlist-prepend) - add one playlist's tracks
  to the top of another.
- [Album Swap](docs/tools.md#album-swap) - swap singles for the album version, for
  one album or every album you've switched to.

**Explore**

- [Most Played](docs/tools.md#most-played) - your most-scrobbled tracks, albums
  or artists, with filters.
- [Ranking Check](docs/tools.md#ranking-check) - songs that may be in the wrong
  ranking playlist.
- [Playlist Reorder](docs/tools.md#playlist-reorder) - sort or shuffle a playlist.
- [Playlist Overlap](docs/tools.md#playlist-overlap) - where a playlist's songs
  sit among other playlists.
- [Forgotten Favourites](docs/tools.md#forgotten-favourites) - songs you played a
  lot but haven't lately.
- [Find More Like This](docs/tools.md#find-more-like-this) - recent music by
  artists similar to a playlist's.
- [Scrobble Fixes](docs/tools.md#scrobble-fixes) - singles to re-file under their
  album on Last.fm.
- [Old Songs on Repeat](docs/tools.md#old-songs-on-repeat) - older songs you've
  played most this year.
- [Listening Visuals](docs/tools.md#listening-visuals) - your listening history as
  art.
- [Song Facts](docs/homepage.md#song-facts) - your own facts to show in the
  full-screen view.
- [Playlist Search](docs/tools.md#playlist-search) - search playlists with any
  combination of conditions.

**Cascade steps**

- [Liked Songs Sync](docs/tools.md#liked-songs-sync) - keep Liked Songs matching
  two playlists.
- [Duplicate Finder](docs/tools.md#duplicate-finder) - find songs that are in more
  than one playlist.
- [Playlist Filter](docs/tools.md#playlist-filter) - add tracks that match
  conditions to another playlist.
- [Playlist Cleanup](docs/tools.md#playlist-cleanup) - remove tracks that don't
  match a rule.
- [Playlist Diff](docs/tools.md#playlist-diff) - find tracks missing from other
  playlists.

**Admin**

- [Snapshots](docs/tools.md#snapshots) - daily copies of your playlists, to
  compare or roll back to.
- [Removal History](docs/tools.md#removal-history) - put back tracks the app has
  removed.
- [Track Search](docs/tools.md#track-search) - search Spotify and preview any
  track.
- [All Playlists](docs/tools.md#all-playlists) - every playlist, with its ID to
  copy.

## Setup

1. Register a Spotify app at https://developer.spotify.com/dashboard:
    - Click **Create app**.
    - Redirect URI: `http://127.0.0.1:8888/callback` (must match exactly).
    - APIs used: **Web API**.
    - Save, then copy the **Client ID** and **Client Secret** from Settings.

2. Install dependencies:

    ```bash
    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    ```

3. Copy `.env.example` to `.env` and fill in `SPOTIFY_CLIENT_ID` and
   `SPOTIFY_CLIENT_SECRET` (`SPOTIFY_REDIRECT_URI` is already set to match
   the redirect URI above).

    The app only lets one Spotify account in: `SPOTIFY_OWNER_ID`. Leave it
    blank for now - the first time you log in, the app shows your Spotify
    user ID and tells you to set it, then restart and log in again.

4. Optionally, set up Last.fm: get a free API key at
   https://www.last.fm/api/account/create, then fill in `LASTFM_API_KEY` and
   `LASTFM_USERNAME`. These need it:
    - Listen Through, Most Played, Ranking Check, Forgotten Favourites, Find
      More Like This, Scrobble Fixes, Old Songs on Repeat and Listening Visuals
    - Album Swap's album suggestions and Detect button, and sorting by play
      count in Playlist Reorder
    - plays, ranks and tags on the homepage

    Everything else works without it.

5. Run the app:

    ```bash
    python app.py
    ```

    Open http://127.0.0.1:8888/, log in with Spotify if prompted, then pick a
    tool from the **Menu**.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests use a temporary data folder and can't reach the network, so they never
touch your playlists or the app's saved files, and they don't need a `.env`.
GitHub Actions runs them on every push and pull request.

It also runs [Ruff](https://docs.astral.sh/ruff/), which looks for mistakes such as
unused imports and undefined names. It doesn't check formatting. To run it yourself:

```bash
ruff check
```

## Dependencies

The requirements files give exact versions, so a deploy gets what the tests ran with.
Dependabot opens one pull request a month with all the updates. Before merging one
that updates `spotipy`, try the app by hand: `spotify/spotify_client.py` changes a
private part of it.

## Trying things out safely

```bash
python demo/serve.py
```

This runs the whole app at http://127.0.0.1:8889/ on made-up songs, playlists and
plays. Everything works, including the tools that change playlists, but it can't
reach Spotify, Last.fm or the app's saved files, so it needs no `.env` and can run
beside the real app. It starts afresh each time, and whenever the code changes.

http://127.0.0.1:8889/demo sets what's playing (including covers that are hard to
take colours from), shows each notification, makes Spotify slow or fail, and resets
everything. Spotify's embedded previews don't work, as the songs aren't real.

If the app starts using another Spotify call, add it to `demo/fake_spotify.py`; a
test fails until it's there.

`.python-version` sets the Python version for both Railway and GitHub Actions.
