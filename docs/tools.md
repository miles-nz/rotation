# Tools

What each tool does, in the same groups as the app's **Menu**. The ones marked
*Requires Last.fm* need the optional Last.fm step in
[Setup](../README.md#setup).

- [Using a tool](#using-a-tool)
- Main: Listen Through ([its own page](listen-through.md)),
  [Cascade](#cascade), [Playlist Prepend](#playlist-prepend),
  [Album Swap](#album-swap)
- Explore: [Most Played](#most-played), [Ranking Check](#ranking-check),
  [Playlist Reorder](#playlist-reorder), [Playlist Overlap](#playlist-overlap),
  [Forgotten Favourites](#forgotten-favourites),
  [Find More Like This](#find-more-like-this),
  [Scrobble Fixes](#scrobble-fixes),
  [Old Songs on Repeat](#old-songs-on-repeat),
  [Listening Visuals](#listening-visuals),
  Song Facts ([with full screen](homepage.md#song-facts)),
  [Playlist Search](#playlist-search)
- Cascade steps: [Liked Songs Sync](#liked-songs-sync),
  [Duplicate Finder](#duplicate-finder), [Playlist Filter](#playlist-filter),
  [Playlist Cleanup](#playlist-cleanup), [Playlist Diff](#playlist-diff)
- Admin: [Snapshots](#snapshots), [Removal History](#removal-history),
  [Track Search](#track-search), [All Playlists](#all-playlists)

## Using a tool

Most tools follow the same pattern:

1. **Configure it**: pick playlist(s) and, where relevant, a condition.
2. **Run it.** Scanning your library can take a few minutes for large playlists,
   and shows a progress screen with a **Cancel** option. The tab's title shows how
   far it's got, and the page reconnects by itself if your connection drops.
3. **Review it.** You get a preview of the changes (tracks to add or remove).
   Select what you actually want, then apply to make the change in Spotify. The
   button says how many tracks it will change, and the page after it links to the
   playlist in Spotify.

### Saved defaults

**Use these** applies your picks for this visit only. **Save as default** also
remembers them, so next time the page opens straight on them, with **Edit** to
change them.

Defaults and the scheduler times on the **Settings** page are stored in
`settings.json` in `DATA_DIR` (the Railway volume in production; gitignored
locally, since it holds playlist IDs).

If you set any of the older `DEFAULT_*`, `CASCADE_AUTO_*` or `SNAPSHOT_HOUR`
variables in `.env.example`, they're copied into `settings.json` the next time
the app starts (never over something already saved in the app). After that,
change those settings in the app; the variables are safe to delete.

## Main

### Cascade

Chains the [Cascade steps](#cascade-steps) together, fetching each playlist only
once no matter how many steps use it, then walks through each step's review
screen in order.

**Save as default** keeps the steps, their order and each step's settings.
Changing a tool's own default doesn't change a Cascade saved this way. One saved
before Cascade kept settings still uses each tool's own default, until you edit
its steps and save it again.

Optionally, turn on the daily scan on the **Settings** page to run the Cascade's
default steps automatically as a read-only scan, every day at one time or on
specific days and times. It needs a saved default Cascade to run. It never
applies changes on its own. If it finds something to review, it posts a summary
and a link back to the app to a Discord or Slack webhook
(`CASCADE_WEBHOOK_URL`), and shows in **Notifications** until you review it.

### Playlist Prepend

Adds every track from one playlist to the top of another, keeping their order
and skipping any already there. Review the list and untick any you don't want
first. There's an opt-in checkbox to also remove the added tracks from the
source playlist (logged in [Removal History](#removal-history)).

### Album Swap

For when a single you've added to your playlists gets a full album release. It
finds the tracks in your playlists that are the single version of an album track,
and swaps them for the album version.

**One album**: search for it, or pick one of up to 5 suggestions: albums you've
recently scrobbled that came out in the last 30 days, if Last.fm is configured.
Then choose the playlists to check.

**Detect Switched Albums** finds the albums for you, from your
[listening history](listening-history.md), and checks your playlists for the
singles of all of them at once. *Requires Last.fm.*

- A song counts as switched once you've played the album version at least twice
  after first playing the single. The first of those plays has to be in the
  period you pick: the last 7, 30, 90, 180 or 365 days, since the start of this
  year (the default), or all time.
- Once you've saved default playlists, **Detect** in the **Menu** runs it on them
  straight away, for this year so far.

Either way, you review the matches first. Each confirmed single is replaced with
the album version in the exact position it occupied.

- When an album has several editions, such as a deluxe, each song goes to the
  earliest one it's on. A track already on any edition is left alone, and so is a
  single that came out more than 4 years before a later edition that includes it.
- If a match is really a different version of the song, ticking **Keep this
  version** instead stops that track being offered again once you submit (undo it
  under Kept versions on the Album Swap page).
- Songs it swaps are added to [Scrobble Fixes](#scrobble-fixes) when their Last.fm
  scrobbles are still filed under the single.

## Explore

### Most Played

*Requires Last.fm.*

Your most-scrobbled tracks, albums or artists (top 25-200, over all time or the
last 7 days to 12 months), with Spotify's release year, genre and popularity so
you can filter them.

With conditions set, it looks past your literal top N to find that many matches:
"top 200 released before 1990" keeps scanning your history until it finds 200
that qualify, or has looked through 40 times that many. Tracks can be added to
an existing or new playlist; albums and artists are read-only.

### Ranking Check

*Requires Last.fm, and your [listening history](listening-history.md).*

Finds songs that may be in the wrong ranking playlist. Pick your ranking
playlists, best first (e.g. one to four), and your yearly playlist ranked best to
worst (it defaults to the playlist named after the current year).

It flags:

- songs whose place in the yearly playlist sits among a different ranking
- songs you've played more (or, over 90 days or more, less) than three quarters
  of comparable songs in the next ranking
- songs whose yearly position is far from how much you've played them this year
- songs in more than one ranking playlist
- yearly songs in no ranking playlist at all

Pick which plays count (the last 7 days to 12 months, this year or all time) and
optionally only check songs added to a ranking playlist in that period.

**How plays are compared**

- What each ranking looks like in plays comes from songs you first heard in the
  period, and every song is measured against that.
- A song you'd heard before the period moves up one ranking at a time, once it
  reaches 3/4 of a typical new song's plays there. Only new songs are suggested
  for moving down.
- Moving up only counts plays since a song went into its current ranking
  playlist, so plays from before you moved it down don't argue for moving it
  back.
- Songs at the bottom of the yearly playlist added in the last 30 days count as
  not ranked yet.

**The results**

The 100 strongest suggestions are listed. Each has a preview, a strength meter
(Mild, Moderate or Strong, which adds up how far past the line each check is) and
small charts showing where the song sits in the yearly playlist and how its plays
compare. For each one you can:

- move it to the suggested ranking playlist with one click (it's added to the
  bottom and taken out of its other ranking playlists)
- mark it as fine, so it isn't flagged again for 6 months while it stays where
  it is (undo it under Dismissed songs on the Ranking Check page)

A switch narrows the list to songs you've played more than their rankings
suggest, showing only those flags and the moves up. Reordering the yearly
playlist is left to you.

### Playlist Reorder

Sorts or shuffles a playlist.

- **Sort** by release date, title, artist, album, genre, popularity, date added,
  duration or (with Last.fm configured) your play count, each ascending or
  descending, with as many tie-breakers as you like (e.g. genre, then newest
  first). Songs with no value for a criterion go at the end.
- **Shuffle** fully at random, spreading each artist's songs apart, in album
  blocks, or favouring recently added songs.

You see the new order first (and can shuffle again), then choose to:

- reorder the playlist itself. It moves songs rather than rewriting the
  playlist, so each keeps its date added, and takes a snapshot first that you can
  roll back to. Local files stay where they are.
- or write the result to a new playlist. Local files are left out.

BPM isn't available, as Spotify has retired it for new apps.

### Playlist Overlap

See one playlist song by song, coloured by which of a set of other playlists
each song is in, up to 10. It defaults to the playlist named after the current
year, coloured by your Ranking Check playlists (change those on Ranking Check),
so you can see at a glance where the songs in your yearly ranking come from.

Each song is a band, top to bottom in playlist order:

- It's shaded from dark to light blue for your best to worst playlist (light to
  dark in dark mode), so the shades show the overall pattern.
- It's marked with that playlist's emoji (e.g. 1️⃣), or its number if its name
  has none, which says exactly which playlist.
- Songs in none of them are pale grey, and songs in more than one are split
  between their colours.

A legend counts each, and hovering over a band (or tapping it on a phone) shows
its position, the song and which playlists it's in. Songs are matched across
releases like [Duplicate Finder](#duplicate-finder), so a remaster still counts
as the single. Read-only, and doesn't need Last.fm.

### Forgotten Favourites

*Requires Last.fm, and your [listening history](listening-history.md).*

Finds tracks you played a lot but haven't played in a while. Pick a minimum
all-time play count and how many months it's been since you last played them
(e.g. at least 20 plays, not in the last 6 months).

Results are listed most played first with their play count and last-played date,
and can be previewed with the embedded player. Tracks already in one of your
playlists or Liked Songs are still shown, flagged with where they are. Select the
ones you want and add them to an existing or new playlist; any that can't be
found on Spotify are listed separately.

### Find More Like This

*Requires Last.fm. ListenBrainz needs no setup.*

Recent music by artists similar to the ones in one or more playlists. Similar
artists come from Last.fm and ListenBrainz (what people listen to together)
rather than Spotify's own recommendations. They're ranked by how many of the
playlist's artists they're similar to, and how closely.

**What it shows**

- Tracks (a few from each artist's recent releases, most played on Last.fm
  first), albums and EPs, or artists with sample tracks.
- Releases from the last few years only (3 by default).
- Optionally, only artists with at most a given number of Last.fm listeners, so
  big names don't crowd out smaller ones.
- Optionally, songs you haven't heard by artists you already know: the
  playlist's own artists, and similar ones in your library or listening history.
  These are ranked in with the new artists, taking at most half the places, and
  without the listener limit.

**What it leaves out**

- Artists already in Liked Songs or your Ranking Check playlists, or that you've
  scrobbled 3 or more times.
- Songs you've heard: any in Liked Songs or your Ranking Check playlists, or
  that you've ever scrobbled.
- Music that isn't really new: live albums, remasters, deluxe and anniversary
  editions, archive releases (takes, demos, rehearsals), compilations of older
  songs and new versions of older songs.

If you haven't saved any Ranking Check playlists, it checks every playlist
instead. The artist scrobble check uses your downloaded
[listening history](listening-history.md); it's skipped until another tool has
downloaded it, rather than starting the 20-minute download itself.

Each suggestion says which of the playlist's artists it's similar to and the
Last.fm tags it shares with the playlist. Add what you want to an existing or new
playlist, snooze a suggestion for 30 days, or never suggest an artist again (both
can be undone on the page).

### Scrobble Fixes

*Requires Last.fm, and your [listening history](listening-history.md).*

Last.fm's API can't edit scrobbles, but its website can re-file every scrobble of
a track under another album in one go. This keeps the worklist for that: songs
whose scrobbles are filed under a single or EP although they're on a full album
you've mostly played (more than 75% of its songs played at least once, under any
release; the single counts towards its own song).

Scan from anywhere. It looks at your whole listening history, so the first run
takes a while. The list is saved with the app's data, so a scan on your phone is
still there when you're at a computer, and **Notifications** shows how many songs
are waiting.

Each song shows the single(s) its scrobbles are filed under and the album it
belongs on, with copy buttons for the artist, track and album and a link to its
page in your Last.fm library, where the edit is made. Then:

- **Mark fixed** takes it off the list and moves its scrobbles to the album in
  the local history, so Most Played, Listening Visuals and the other tools see
  the edit straight away.
- **Verify with Last.fm** re-reads the song's scrobbles from Last.fm to confirm
  the edit took (slow for a song played over many years), and puts it back on
  the list if they're still under the single.
- **Leave on single** hides a song from later scans.

Fixed songs and ones left on the single are listed further down the page, where
they can be put back on the list.

While Spotify is limiting the app, **Use saved lookups only** scans without
asking it for anything. Artists that haven't been looked up yet are skipped.

### Old Songs on Repeat

*Requires Last.fm, and your [listening history](listening-history.md).*

The songs you've played most in a year (the current one by default) that were
released before it. Pick the year, how many songs to show (top 50 by default)
and, optionally, a minimum play count. An optional checkbox keeps only songs you
first discovered that year (no plays before it).

Release years prefer the version already in your playlists, so a remaster or
compilation doesn't make an old song look new. Results work like
[Forgotten Favourites](#forgotten-favourites): previews, "already in" flags, and
adding the ones you want to an existing or new playlist.

### Listening Visuals

*Requires Last.fm, and your [listening history](listening-history.md).*

Your listening history as art. Read-only. Each picture can be downloaded as a
PNG, and its settings are remembered in the browser. Album art comes from
Last.fm, with a Spotify search for albums Last.fm has no art for.

**Listening Shape** draws every track you played as a glowing stroke, placed by
when you played it (in your browser's time zone) and coloured from its album art,
so each listening session reads as one strand. Hover a strand to see what it was.
Show the last 7, 30 or 90 days, the last 12 months or a custom range of up to a
year, and switch instantly between five shapes:

- a clock (one ring per day)
- a week clock (one ring per week, Monday to Sunday)
- day rows
- week rows
- a long exposure (every day stacked onto one 24-hour ring, so the times you
  listen most glow brightest)

**Artist river** is a streamgraph of your top 5-30 artists (15 by default). Each
is a band whose thickness is your plays of them that week, so obsessions swell
and fade while long-term favourites flow underneath.

- Each band is coloured from the art of the artist's most-played album of all
  time, so it stays the same whatever range you pick.
- Optionally include everyone else as a faint band along the top, so the river's
  width is all your listening.
- Show the last 3, 6 or 12 months, all time or a custom range. Ranges over two
  years are drawn by month.
- Hover a band to see that artist's plays that week.

**Colour of your month** turns a month into tiles coloured by the album art of
what you played in each. Choose a calendar with one tile per day, or an hour grid
with one row per day and one column per hour. Step back through past months, and
hover a tile for its plays, top albums and top tracks. There are five styles:

- top album: the colour of the album you played most
- blend: every play's colour mixed in OKLab, which keeps mixes from turning muddy
- weave: a mosaic shared out between albums by plays
- stripes: each play as a band, in order, as wide as it lasted
- gradient: flowing through the album colours in the order played

### Playlist Search

Searches one or more playlists with any combination of conditions (the same ones
as [Playlist Filter](#playlist-filter)), optionally excluding tracks already in
other playlists (including a different version of the same song). Read-only until
you pick tracks from the results and add them to an existing or new playlist.

## Cascade steps

These work on their own, or chained together in a [Cascade](#cascade).

### Liked Songs Sync

Keeps your Liked Songs in sync with the union of two playlists. It reads both
playlists and your current Liked Songs, adds what's missing, and removes liked
tracks that are no longer in either playlist.

### Duplicate Finder

Pick two or more playlists and find tracks that appear in more than one of them,
with the date each copy was added. Untick the playlist(s) to remove each
duplicate from; a tick means the song stays there. A song that's in one playlist
twice is listed once for it, and unticking it removes both copies: Spotify can't
remove just one.

It also catches the same song on different releases (e.g. the single and the
album cut): same artists, same title once version suffixes like "- Remastered
2011" are stripped, and lengths within 2 seconds.

Anything you mark as not a duplicate stays hidden from later scans until another
copy turns up (in another playlist, or on another release). Marks can be undone
from the Duplicate Finder page.

### Playlist Filter

Pick one or more playlists and one or more conditions, and add every track that
matches all of them to another playlist. Conditions can be on added date, release year,
popularity, duration, explicit, artist name, track name or genre.

The destination can be an existing playlist, a brand new one, or this year's: the
one you own named after the current year (e.g. "2026"), made when you first add
songs to it if you don't have it yet. With the condition "Release year is this
year", a saved default moves on to the new year by itself each January, at
midnight in [your time zone](homepage.md#time-zone).

It flags tracks already in the destination, and unchecks any that look like the
same song on a different release (e.g. a remaster) as a track already there. Live
versions, edits and remixes count as different songs, as in
[Duplicate Finder](#duplicate-finder).

Tick **Ignore** on a match to stop it being suggested for that playlist again, in
any scan, a Cascade or the scheduled auto-scan. Unlike a Playlist Diff snooze, it
doesn't run out. Undo it under Ignored songs on the Playlist Filter page.

### Playlist Cleanup

Pick a playlist and a rule for what to keep (added date, release year,
popularity, duration, explicit, artist name, track name or genre). Everything
that doesn't match gets removed.

### Playlist Diff

Pick one or more source playlists and one or more target playlists, and find
tracks in the sources that aren't in any target. A different version of the same
song (same artist, album and title) counts as already there. Preview each one,
then choose which target(s) to add it to.

Tracks you don't want right now can be snoozed instead, so they aren't suggested
again for 30 days, in any diff, a Cascade or the scheduled auto-scan. Active
snoozes are listed on the Playlist Diff page, where they can be un-snoozed early.

## Admin

### Snapshots

Once a day (at the hour set on the **Settings** page, 4am UTC until you save it), every
playlist you own plus Liked Songs is snapshotted if it's changed since its last
snapshot. This runs whether or not the Cascade auto-scan is enabled. **Snapshot
now** runs it straight away.

Pick a snapshot to see what's been added and removed since. You can put selected
tracks back (at the end of the playlist, or re-liked), or roll the whole playlist
back to it after a confirmation screen. A rollback snapshots the playlist first
so it can be undone.

Snapshots are kept until 90 days after a newer one replaced them, and the latest
one is always kept while you have the playlist.

### Removal History

Logs every track that Duplicate Finder or Playlist Cleanup removes (standalone or
in a Cascade), that Playlist Prepend takes out of its source, or that Ranking
Check or the homepage moves out of a ranking playlist. It keeps the last 20
removals, so you can put tracks back later: all of them or just the ones you
pick. Restored tracks go back in their original positions if the playlist hasn't
changed since, otherwise at the end.

### Track Search

Searches Spotify's catalog, and previews any track with the embedded player.

### All Playlists

Lists every playlist in your library, with a box to filter them by name. Click a
name or ID to copy it.
