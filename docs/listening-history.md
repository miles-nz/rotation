# Listening history

Several tools use a local copy of every Last.fm scrobble, kept in a SQLite
database at `.lastfm_cache/scrobbles.sqlite3`:

- Forgotten Favourites
- Old Songs on Repeat
- Ranking Check
- Scrobble Fixes
- Listening Visuals
- Listen Through
- Most Played's First/Last Played filters
- Album Swap's Detect Switched Albums
- sorting by play count in Playlist Reorder

The first of these you use downloads your full history. That takes about 20
minutes, with a progress screen and **Cancel**; a cancelled download carries on
where it stopped next time. After that, each run only fetches new scrobbles.

The homepage's plays and ranks, and Find More Like This, use the history too,
but only once another tool has downloaded it.

## Backing it up

Local runs and Railway each keep their own copy, so each downloads your history
once. To back up a copy (or move it between them), snapshot it with SQLite
rather than copying the file directly, since recent writes can still be in a
separate `-wal` file:

```bash
sqlite3 .lastfm_cache/scrobbles.sqlite3 ".backup scrobbles-backup.sqlite3"
```
