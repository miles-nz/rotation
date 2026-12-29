![rotation](static/wordmark.png)

# rotation

A small local web app for managing a Spotify library. The homepage shows the
song playing now and what the app knows about it; everything else is in the
**Menu**.

## Homepage

The homepage shows what's playing on any of your Spotify devices, with
previous, pause and next buttons (these need Spotify Premium), or the last
song you played when nothing is. It checks for a new song every 10 seconds
while the page is on screen, every 30 when nothing is playing, and not at all
in the background, since Spotify limits how much an app can ask. A "(feat. X)"
is left out of the title when X is already among the artists shown. Long
titles, artists and albums shrink to fit, then end in "…"; click or tap one to
see all of it. Hover over the year for the release date. On a phone the song
fills the screen, and the rest is a swipe down or a tap on the arrow away. In a
window at least 1000px wide, the cover is bigger, and every page is wider. Under the song:

- **Track plays**, **Track rank** and **First scrobbled** - how often you've scrobbled it,
  on any release, where that puts it among all the songs you've played, and
  when you first did. **Artist plays** and **Artist rank** are the same for
  its first artist. Equal counts share a rank. A row of buttons sets the
  plays and ranks to the last 30, 90, 180 or 365 days, or all time, and your
  choice is remembered in each browser. Requires Last.fm, and the listening
  history to have been downloaded by another tool (see Listening history
  below).
- **Listen Through** - the date it was heard, or whether it's due, skipped,
  unavailable in your country or not included, during a listen-through.
- **Tags** - its top three tags on Last.fm, or its artist's when it has none
  of its own, which is most songs. Kept for 30 days. Requires Last.fm.
- **Playlists** - the other playlists you own that it's in, on any release (the
  same match as Duplicate Finder). **Add** puts it at the end of one, after a
  confirm step. This list comes from the daily snapshot and the last time
  the app read each playlist, so a change made in Spotify can take up to a
  day to show. The ranking playlists are refreshed at most every 10 minutes
  while you use the page.
- **Ranking** - which of your ranking playlists it's in (the ones saved on
  the Ranking Check page). Pick another and confirm to move it: it's added to
  the bottom of that playlist, taken out of the others and logged in Removal
  History. Nothing changes until you confirm. The confirm step stays for the
  song you picked it for, even once the next one starts. If the song's
  ranking has changed in the meantime, nothing is moved.

The background takes its colours from the cover, faintly for a muted one and
not at all for a black and white one. The browser works them out from the image
itself, and keeps them pale (or dark, in dark mode) enough to read the text on.
Yellow doesn't survive being darkened, so in dark mode it's a bright glow in the
top corner instead, away from the text. Everything that's green elsewhere,
like selected buttons and outlines, takes the cover's main colour too, deep in
light mode and pale in dark mode, or black or white when it has none. The menu
and notifications take the same colours when opened over the homepage; the
tools' own pages stay plain and green.
In dark mode the logo's lines take the main colour too, as black wouldn't show
up. Its dot takes one of the most saturated colours on the cover, whichever is
least like the colours around it, or white if none would stand out.
The number on the bell is on the same colour as the dot.
Turn this off on the **Settings** page for a plain background and green buttons.

The name next to the logo is in Comfortaa Bold, made slightly thicker. The font
is in `templates/home.html`, with only the letters in "rotation", so nothing
loads from Google. Its licence is in `static/comfortaa-licence.txt`.

Everything else is in Inter, so it looks the same on every device. It's spaced
slightly tighter, to be about as wide as San Francisco. The fonts and their
licence are the `inter-` files in `static/`. Letters they don't have, such as
Japanese ones, use the device's own font.

The logo is at the top left of every page. Away from the homepage, it's a link back
to it. In dark mode it's green there, instead of the cover's colour.

The shine on the logo goes round when you hover over it or tap it. It can also
follow your phone as you tilt it: turn that on under **Settings > Logo tilt**, on the
phone itself. It's saved in that browser, and needs the app to be on https. An
iPhone asks for permission, and may forget it once the app is closed; tapping
the logo on the homepage asks again.

The **Menu** opens over the page you're on, from any page, so closing it
leaves what you'd ticked or typed as it was. Cascade, Playlist Prepend and
Album Swap have a button that runs your saved default straight away, and
**Options** to choose something else first. The menu's round button is at the
top right of every page, with an X in the same place to close it. On a phone it
floats at the bottom left instead, and turns into the X. **Settings** and
**Log out** are at the top of the menu, or at the bottom right on a phone.

**Notifications** (the bell next to the menu button) lists what needs
doing, with a count of them on every page. On a phone, the bell is at the top
right of the homepage and isn't on other pages. It can show:

- a daily snapshot or scheduled Cascade scan that failed, with **Try again**
- songs a scheduled Cascade scan found for you to review
- songs waiting on Scrobble Fixes

Each one goes away once it's dealt with.

**Settings > Time zone** decides when a new year starts, for everything that uses
the current year: Playlist Filter and the other tools with a "Release year is
this year" condition, Old Songs on Repeat, Ranking Check, Playlist Overlap and
Album Swap. On Automatic, it's the time zone of the browser you last opened the
app in. Scheduled scans and snapshots still run at a set hour in UTC.

### Full screen

The button next to the bell fills the screen with the song that's playing, for a
TV or other large screen: the cover, over a blurred copy of itself, with the logo
and progress bar. It isn't on phones. The close button and the pointer hide after 3 seconds and
come back when the mouse moves, and Esc closes it too. The screen stays on while
it's open, where the browser allows that. It asks Spotify for nothing extra.

On the **Settings** page:

- **Full-screen layout** - Side by side, or Edge to edge, where the cover is as
  tall as the screen.
- **Full-screen stats and facts** - whether to show, a few seconds each, your plays
  of the song and its rank, when you first played it, and your plays of its artist
  (all time). Without them, or for a song that has none, the rest is bigger or
  moves to the middle.

Facts about a song are shown in between its stats. They only come from the
**Song Facts** page, in the menu, where you add them yourself, one song at a time or
pasted in for several. The app never looks any up. They show for every release of
the song. They're kept in `song_facts.json` in `DATA_DIR`, which is gitignored, so
local runs and Railway each have their own.

## Tools

- **Liked Songs Sync** - keeps your Liked Songs in sync with the union of
  two playlists: reads both playlists, reads your current Liked Songs, adds
  what's missing, and removes liked tracks that are no longer in either
  playlist.
- **Duplicate Finder** - pick two or more playlists and find tracks that
  appear in more than one of them, with the date each copy was added, so
  you can untick the playlist(s) to remove each duplicate from (a tick means
  the song stays there). It also
  catches the same song on different releases (e.g. the single and the
  album cut): same artists, same title once version suffixes like
  "- Remastered 2011" are stripped, and lengths within 2 seconds. Anything
  you mark as not a duplicate stays hidden from later scans until another
  copy turns up (in another playlist, or on another release); marks can be
  undone from the Duplicate Finder page.
- **Track Search** - search Spotify's catalog and preview any track with
  the embedded player.
- **All Playlists** - lists every playlist in your library; click a name or
  ID to copy it.
- **Playlist Filter** - pick one or more playlists and one or more
  conditions (added date, release year, popularity, duration, explicit,
  artist name, track name, or genre), and add every matching track to
  another playlist - an existing one, a brand new one, or this year's: the
  one you own named after the current year (e.g. "2026"), made when you first
  add songs to it if you don't have it yet. With the condition "Release year is
  this year", a saved default moves on to the new year by itself each January,
  at midnight in your time zone (see **Settings > Time zone**).
  Flags tracks already in the destination, and unchecks any that look like
  a different version (remaster, live, single edit, etc.) of a track already
  there.
- **Playlist Cleanup** - pick a playlist and a rule for what to keep (added
  date, release year, popularity, duration, explicit, artist name, track
  name, or genre); everything that doesn't match gets removed.
- **Playlist Diff** - pick one or more source playlists and one or more
  target playlists, and find tracks in the sources that aren't in any
  target (a different version of the same song - same artist, album and
  title - counts as already there). Preview each one, then choose which
  target(s) to add it to. Tracks you don't want right now can be snoozed
  instead, so they aren't suggested again for 30 days - in any diff, a
  Cascade, or the scheduled auto-scan. Active snoozes are listed on the
  Playlist Diff page, where they can be un-snoozed early.
- **Playlist Search** - search one or more playlists with any combination
  of conditions (the same ones as Playlist Filter), optionally excluding
  tracks already in other playlists (including a different version of the
  same song). Read-only until you pick tracks from the results and add
  them to an existing or new playlist.
- **Playlist Prepend** - add every track from one playlist to the top of
  another, keeping their order and skipping any already there. Review the
  list and untick any you don't want first. There's an opt-in checkbox to
  also remove the added tracks from the source playlist (logged in Removal
  History).
- **Album Swap** - when a single you've added to your playlists gets a full
  album release, search for the album (or pick one of up to 5 suggestions:
  albums you've recently scrobbled on Last.fm that came out in the last 30
  days, if Last.fm is configured), choose the playlists to check, and it
  finds tracks that are the single version of an album track. Review the
  matches, then each confirmed single is replaced with the album version in
  the exact position it occupied. If a match is really a different version of
  the song, ticking **Keep this version** instead stops that track being offered again
  once you submit (undo it under Kept versions on the Album Swap page). Songs it swaps are added to Scrobble Fixes
  (below) when their Last.fm scrobbles are still filed under the single.
- **Scrobble Fixes** - Last.fm's API can't edit scrobbles, but its website
  can re-file every scrobble of a track under another album in one go. This
  keeps the worklist for that: songs whose scrobbles are filed under a
  single or EP although they're on a full album you've mostly played (more
  than 75% of its songs played at least once, under any release - the
  single counts towards its own song). Scan from anywhere (it looks at your
  whole listening history, so the first run takes a while); the list is
  saved with the app's data, so a scan on your phone is still there when
  you're at a computer. Each song shows the single(s) its scrobbles are
  filed under and the album it belongs on, with copy buttons for the
  artist, track and album and a link to its page in your Last.fm library
  where the edit is made. **Mark fixed** takes it off the list and moves its
  scrobbles to the album in the local history, so Most Played, Listening
  Visuals and the other tools see the edit straight away; **Verify with
  Last.fm** re-reads the song's scrobbles from Last.fm to confirm the edit
  took (slow for a song played over many years) and puts it back on the
  list if they're still under the single; **Leave on single** hides a song
  from later scans. **Notifications** shows how many songs are waiting. Requires
  Last.fm to be configured (see Setup), and the first run downloads your
  listening history (see Listening history below).
- **Cascade** - chain the tools above together, fetching each playlist only
  once no matter how many steps use it, then walk through each step's
  review screen in order. Optionally, turn on the daily scan on the
  **Settings** page to run the Cascade's default steps automatically as a
  read-only scan (every day at one time, or on specific days/times)
  - it never applies changes on its own, but if it finds something to
  review it posts a summary and a link back to the app to a Discord or
  Slack webhook (`CASCADE_WEBHOOK_URL`) and shows in **Notifications**
  until you review it.
- **Most Played** - see your most-scrobbled tracks, albums, or artists from
  Last.fm (top 25-200, over all time or the last 7 days to 12 months),
  enriched with Spotify metadata (release year, genre, popularity) so you
  can filter them. With conditions set, it looks past your literal top N to
  find that many matches - "top 200 released before 1990" keeps scanning
  your history until it finds 200 that qualify. Tracks can be added to an
  existing or new playlist; albums and artists are read-only. Requires
  Last.fm to be configured (see Setup).
- **Forgotten Favourites** - find tracks you played a lot but haven't
  played in a while: pick a minimum all-time play count and how many months
  it's been since you last played them (e.g. at least 20 plays, not in the
  last 6 months). Results are listed most played first with their play
  count and last-played date, and can be previewed with the embedded
  player. Tracks already in one of your playlists or Liked Songs are still
  shown, flagged with where they are. Select the ones you want and add them
  to an existing or new playlist; any that can't be found on Spotify are
  listed separately. The first run downloads your full Last.fm listening
  history (see Listening history below), which takes about 20 minutes.
  Requires Last.fm to be configured (see Setup).
- **Find More Like This** - recent music by artists similar to the ones
  in one or more playlists. Similar artists come from Last.fm and
  ListenBrainz (what people listen to together) rather than Spotify's own
  recommendations, and are ranked by how many of the playlist's artists
  they're similar to, and how closely. Artists already in Liked Songs or your
  Ranking Check playlists (every playlist if you haven't saved those), or
  that you've scrobbled 3 or more times, are left out. The scrobble check uses your downloaded listening history (see
  Listening history below); it's skipped until another tool has downloaded
  it, rather than starting the 20-minute download itself. Show tracks (a few from each
  artist's recent releases, most played on Last.fm first), albums and EPs,
  or artists with sample tracks; limit it to releases from the last few
  years (3 by default) and, optionally, to artists with at most a given
  number of Last.fm listeners so big names don't crowd out smaller ones.
  Optionally, also suggest songs you haven't heard by artists you already
  know - the playlist's own artists and similar ones in your library or
  listening history - ranked in with the new artists (taking at most half
  the places, and without the listener limit). A song counts as heard if
  it's in Liked Songs or your Ranking Check playlists (every playlist if
  you haven't saved those), or you've ever scrobbled it. Live albums, remasters, deluxe and anniversary editions,
  archive releases (takes, demos, rehearsals), compilations of older songs
  and new versions of older songs don't count as new. Each suggestion says which of the playlist's artists
  it's similar to and the Last.fm tags it shares with the playlist. Add
  what you want to an existing or new playlist, snooze a suggestion for 30
  days, or never suggest an artist again (both can be undone on the page).
  Requires Last.fm to be configured (see Setup); ListenBrainz needs no
  setup.
- **Old Songs on Repeat** - the songs you've played most in a year (the
  current one by default) that were released before it. Pick the year, how
  many songs to show (top 50 by default) and, optionally, a minimum play
  count. An optional checkbox keeps only songs you first discovered that
  year (no plays before it). Release years prefer the version already in your playlists, so a
  remaster or compilation doesn't make an old song look new. Results work
  like Forgotten Favourites: previews, "already in" flags, and adding the
  ones you want to an existing or new playlist. Requires Last.fm to be
  configured (see Setup).
- **Ranking Check** - find songs that may be in the wrong ranking playlist.
  Pick your ranking playlists, best first (e.g. one to four), and your
  yearly playlist ranked best to worst (it defaults to the playlist named
  after the current year). It flags songs whose place in the yearly
  playlist sits among a different ranking, songs you've played more (or,
  over 90 days or more, less) than three quarters of comparable songs in
  the next ranking, songs whose yearly position is far from how much you've
  played them this year, songs in more than one ranking playlist, and
  yearly songs in no ranking playlist at all. Pick which plays count - the
  last 7 days to 12 months, this year or all time - and optionally only
  check songs added to a ranking playlist in that period. What each
  ranking looks like in plays comes from songs you first heard in the
  period, and every song is measured against that. A song you'd heard
  before the period moves up one ranking at a time, once it reaches 3/4
  of a typical new song's plays there; only new songs are suggested for
  moving down. Moving up only counts plays since a song went into its
  current ranking playlist, so plays from before you moved it down don't
  argue for moving it back. Songs at
  the bottom of the yearly playlist added in the last 30 days count as not
  ranked yet. The 100 strongest suggestions are listed, each with a
  strength meter (Mild, Moderate or Strong - it adds up how far past the
  line each check is) and small charts showing where the song sits in the
  yearly playlist and how its plays compare, plus a preview; move a song
  to the suggested ranking playlist with one click (it's added to the
  bottom and taken out of its other ranking playlists),
  or mark it as fine so it isn't flagged again for 6 months while it stays
  where it is. A switch narrows the list to songs you've played more than
  their rankings suggest, showing only those flags and the moves up.
  Reordering the yearly playlist is left to you. Requires Last.fm to be
  configured (see Setup), and the first run downloads your listening
  history (see Listening history below).
- **Playlist Overlap** - see one playlist song by song, coloured by which
  of a set of other playlists each song is in. It defaults to the playlist
  named after the current year, coloured by your Ranking Check playlists
  (change those on Ranking Check), so you can see at a glance where the
  songs in your yearly ranking come from. Each song is a band, top to
  bottom in playlist order, shaded from dark to light blue for your best to
  worst playlist (light to dark in dark mode) and marked with that
  playlist's emoji (e.g. 1️⃣), or its number if its name has none - so the
  shades show the overall pattern and the emoji says exactly which
  playlist. Songs in none of them are pale grey, and songs in more than one are split between their colours. A
  legend counts each, and hovering over a band (or tapping it on a phone)
  shows its position, the song and which playlists it's in. Songs are
  matched across releases like Duplicate Finder, so a remaster still counts
  as the single. Read-only, and doesn't need Last.fm.
- **Listening Visuals** - your Last.fm listening history as art.
  **Listening Shape** draws every track you played as a glowing stroke,
  placed by when you played it (in your browser's time zone) and coloured
  from its album art, so each listening session reads as one strand. Switch
  instantly between five shapes: a clock (one ring per day), a week clock
  (one ring per week, Monday to Sunday), day rows, week rows, and a long
  exposure (every day stacked onto one 24-hour ring, so the times you
  listen most glow brightest). Show the last 7, 30 or 90 days, the last 12
  months or a custom range of up to a year, hover a strand to see what it
  was, and download the picture as a PNG. Album art comes from Last.fm,
  with a Spotify search for albums Last.fm has no art for.
  The **artist river** is a streamgraph of your top 5-30 artists (15 by
  default): each is a band whose thickness is your plays of them that
  week, so obsessions swell and fade while long-term favourites flow
  underneath. Each artist's band is coloured from the art of their
  most-played album of all time, so it stays the same whatever range you
  pick. Optionally include everyone else as a faint band along the
  top, so the river's width is all your listening. Show the last 3, 6 or
  12 months, all time or a custom range - ranges over two years are drawn
  by month. Hover a band to see that artist's plays that week, and
  download the river as a PNG. **Colour of your month** turns a month into
  tiles coloured by the album art of what you played in each, in one of
  five styles: top album (the colour of the album you played most), blend
  (every play's colour mixed in OKLab, which keeps mixes from turning
  muddy), weave (a mosaic shared out between albums by plays), stripes
  (each play as a band, in order, as wide as it lasted) or gradient
  (flowing through the album colours in the order played).
  Choose a calendar with one tile per day, or an hour grid with one row
  per day and one column per hour. Step back through past months, hover a
  tile for its plays, top albums and top tracks, and download the picture
  as a PNG. Each
  visualisation's settings are remembered in the browser. Read-only. Requires Last.fm to be configured
  (see Setup), and the first run downloads your listening history (see
  Listening history below).
- **Removal History** - every track Duplicate Finder or Playlist Cleanup
  removes (standalone or in a Cascade), or Ranking Check or the homepage
  moves out of a ranking playlist, is logged, keeping the last 20
  removals, so you can put tracks back later - all of them or just the
  ones you pick. Restored tracks go back in their original positions if
  the playlist hasn't changed since, otherwise at the end.
- **Playlist Reorder** - sort or shuffle a playlist. Sort by release date,
  title, artist, album, genre, popularity, date added, duration, or (with
  Last.fm configured) your play count, each ascending or descending, with
  as many tie-breakers as you like (e.g. genre, then newest first). Songs
  with no value for a criterion go at the end. Shuffle fully at random,
  spreading each artist's songs apart, in album blocks, or favouring
  recently added songs. You see the new order first (and can shuffle
  again), then choose to reorder the playlist itself - moving songs rather
  than rewriting it, so each keeps its date added, after a snapshot you can
  roll back to - or write the result to a new playlist. Local files stay
  where they are when reordering in place and are left out of a new
  playlist. BPM isn't available, as Spotify has retired it for new apps.
- **Listen Through** - hear a large part of your library once, in one
  shuffled order, keeping your place as you go. Requires Last.fm to be
  configured (see Setup). Tick the playlists you own (and optionally Liked
  Songs) that it should draw from, then **Save and build song list**, which
  reads them (ones that haven't changed come from the saved copy) and syncs
  your scrobbles. The choices are saved with the app's data
  (`listen_through.json`, and the song list itself in
  `listen_through_pool.json`, with the local file swaps and transition
  suggestions in `listen_through_swaps.json` and
  `listen_through_pairs.json`; all gitignored), so they're the same from
  every device. **Artists to filter**: add an artist and only the songs you
  tick are kept, including songs they're a feature on, most played first;
  artists you don't add keep all their songs. Picks made somewhere else can
  be pasted in as JSON (song key to true or false, keys made the same way
  the page makes them). Then the same song on different releases is
  collapsed to one - the same match as Duplicate Finder: same artists, same
  title ignoring labels like "Remastered", at nearly the same length -
  keeping the album version over a single's and a compilation's, and the
  earliest release over a later edition. The page counts how the list got to
  its size, with each step (held back by the artist filter, duplicates
  removed, local files) open to browse and search. Local files can't be
  added to a Spotify playlist, so each one is swapped for the Spotify
  version of the song: **Look for Spotify versions** searches for every
  local file (a few minutes, saved as it goes), then you review them - pick
  one of up to three suggestions, leave the file out, or approve every close
  match (same title, first artist and about the same length) in one go.
  Nothing is used until you approve it, and a local file without an approved
  swap stays out of the list. An approved swap goes through the artist
  filter and duplicate removal like any song.

  **Transitions** keep songs that run into each other on an album together,
  in order, when the list is shuffled. **Find transitions** suggests every
  pair of songs that sit next to each other on an album (the same disc,
  track n and n + 1), with how many times you've played them back to back
  according to your scrobbles, so the pairs you've actually listened to that
  way come first. Confirm or reject each one (per pair, or a whole album at
  a time), and ▶ **Play the join** to hear the last 12 seconds of the first
  song run into the second on your active Spotify device - that needs
  Spotify Premium and permission to control playback, so after this update
  you'll be asked to log in again. Where only one song of a pair is in the
  list (and you've played the two back to back a few times), the pair is
  suggested too; joining it adds the missing song to the list, and nothing
  is added unless you join it. Joined pairs that follow on from each other
  string together into one run. Your answers are saved, so finding
  transitions again (after changing the sources or ticks) never loses them.
  **Add a song that's missing** finds a song by name (or takes a Spotify
  song link): the song goes into the list if it isn't already (no playlist
  is changed), and its pairs with the songs either side of it on its album
  always show in that album, even under "Played back to back", to join or
  not. If the song is in the list from another release, the pasted one
  replaces it when it sits with the rest of its album there, and otherwise
  the listed one is used. It can be taken out again.

  **Start** (tick to confirm the list is final) shuffles the song list with
  each artist's songs spread apart (by the first artist credited, so a song
  with a featured artist counts as the main artist's) and joined runs kept
  together, saves the
  order (`listen_through_run.json`, gitignored) and makes a private
  playlist, "Listen Through: up next", with the first 500 songs - play it in
  order with shuffle off. The app holds the full order, since a Spotify
  playlist can't hold more than 10,000 songs; that playlist is the only one
  it changes, and the list is fixed from then on. A song counts as **heard**
  the first time it's scrobbled after the start, from anywhere, and as
  **skipped** once 5 of the 10 songs after it have been heard; skipped songs
  are listed and can be put back (they go to the front of up next and aren't
  counted as skipped again), or marked as played by hand if you did play them
  and Last.fm missed it (they count as heard from then on). Scrobbles are matched to songs by artist and
  title with accents, punctuation and spacing ignored ("Andres" is "Andrés",
  "L.A.B." is "l.a.b"). A scrobble with no exact match is matched again more
  loosely: the title's words, in the same order, with a trailing "(Radio Edit)",
  "(Single Version)" or "(Album Version)" ignored, by an artist whose name is
  within the other's ("Hall & Oates" is "Daryl Hall & John Oates"). When a song
  is in the order twice the copy still coming up gets the credit,
  not one already passed over; and when every copy named exactly like a
  scrobble has been heard, the same song under a looser name (an album
  version and its "- Radio Edit") takes the play. A song Spotify can't play in your market
  (it's checked against the up next playlist, and once for each skipped
  song) is set aside as **unavailable**: not skipped, not in up next, listed
  on the Skipped page, and checked again each update in case it comes back.
  Every hour, and when you open the page, the
  scrobbles are synced and up next is brought up to date: heard and skipped
  songs come out and it's topped back up to 500, never splitting a joined
  run. When the songs it keeps are already in order it only takes songs out
  and puts new ones in, so the song playing isn't disturbed. The page shows
  where to start next, the last song you listened to, and how many songs are
  heard, skipped and left. Links under **Look closer** open more views, each
  100 rows to a page: **Songs** (every song with its status and the date it was first
  scrobbled on Last.fm, newest heard first, filterable and searchable), **Out of order** (songs played 10 or
  more songs ahead of the next one due, skipped songs you went back to, and
  repeats), **Outside the list** (what you've played since the start that
  isn't in the order, with the nearest title in the list - a quick way to
  spot a name Last.fm wrote differently) and **Artists** (heard, skipped and
  left per first artist), alongside **Skipped**. **Recent plays** lists every
  play since the start, newest first, marked *in order*, *out of order*
  (played ahead, gone back to or repeated) or *outside the list*. **Per day**
  counts songs heard and other plays each day, in the browser's timezone.
  **Albums** shows albums with something heard, by the share of the album's
  songs in the order heard (sortable: highest or lowest %, fewest left, most
  heard, most recent, name); albums with nothing heard are left out, and
  finished albums are on their own tab. **End this listen-through** forgets the order and
  progress (the playlist is left) so you can choose songs and start again.
  **Add a song** on that page puts a song found by name (or link) in at a
  random place among the songs still to come, leaving the rest of the order
  and your progress as they are.
  **Change the song list** opens the setup again during a listen-through:
  change sources, artist ticks, local files or transitions, then **Apply
  changes** keeps every song heard or skipped so far and reshuffles
  everything still to come from the list as it now is, so nothing ever
  needs a restart.
  Each copy of the app keeps its own setup; **Move this setup to another
  copy** downloads the sources, artist ticks, local file and transition
  suggestions and answers as one file, which the other copy imports.
  During a listen-through the file includes it too (**Download a backup**
  on its page): if a copy loses the listen-through, importing the file
  brings the order back, and progress comes back from your scrobbles.
- **Snapshots** - once a day (at the hour set on the **Settings** page,
  4am UTC by default), every
  playlist you own plus Liked Songs is snapshotted if it's changed since
  its last snapshot. Pick a snapshot to see what's been added and removed
  since, put selected tracks back (at the end of the playlist, or re-liked),
  or roll the whole playlist back to it after a confirmation screen. A
  rollback snapshots the playlist first so it can be undone. Snapshots are
  kept until 90 days after a newer one replaced them. Runs whether or not
  the Cascade auto-scan is enabled.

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

    Optionally, to enable Most Played, Forgotten Favourites, Find More Like This, Old Songs on
    Repeat, Ranking Check and Album Swap's album suggestions, also fill in `LASTFM_API_KEY` and `LASTFM_USERNAME` -
    get a free API key
    at https://www.last.fm/api/account/create. Everything else works
    without them.

4. Run the app:
    ```bash
    python app.py
    ```
    Open http://127.0.0.1:8888/, log in with Spotify if prompted, then pick
    a tool from the **Menu**. Each one follows the same pattern:
    configure it (pick playlist(s) and, where relevant, a condition), then
    run it. **Use these** applies your picks for this visit only; **Save as
    default** also remembers them, so next time the page opens straight on
    them, with **Edit** to change them. Defaults and the scheduler times on
    the **Settings** page are stored in `settings.json` in `DATA_DIR` (the
    Railway volume in production; gitignored locally, since it holds
    playlist IDs). If you set any of the older `DEFAULT_*`, `CASCADE_AUTO_*`
    or `SNAPSHOT_HOUR` variables in `.env.example`, they're copied into
    `settings.json` the next time the app starts (never over something
    already saved in the app). After that, change those settings in the
    app; the variables are safe to delete. Scanning your library can take a few minutes for large
    playlists, and shows a progress screen with a **Cancel** option. Once
    it finishes you get a preview of the changes (tracks to add/remove) -
    review it and select what you actually want, then apply to make the
    change in Spotify.

## Listening history

Forgotten Favourites, Old Songs on Repeat, Ranking Check, Listening Visuals and Most Played's
First/Last Played filters use a local copy of every Last.fm scrobble, kept in a SQLite database at
`.lastfm_cache/scrobbles.sqlite3`. The first tool that needs it downloads
your full history (about 20 minutes, with a progress screen and **Cancel** -
a cancelled download carries on where it stopped next time); after that,
each run only fetches new scrobbles.

Local runs and Railway each keep their own copy, so each downloads your
history once. To back up a copy (or move it between them), snapshot it with
SQLite rather than copying the file directly, since recent writes can still
be in a separate `-wal` file:

```bash
sqlite3 .lastfm_cache/scrobbles.sqlite3 ".backup scrobbles-backup.sqlite3"
```

## Deploying to Railway

The app ships with a `Procfile` (`gunicorn app:app --bind 0.0.0.0:$PORT
--workers 1 --threads 8`), so Railway can build and run it with no extra
config. Keep it to one worker: background jobs and their progress live in
memory, so a second worker process wouldn't see them. The threads let a slow
request (like Album Swap's suggestions) run without holding up the others.

1. In Railway, create a new project from this GitHub repo.
2. Under the service's **Variables**, add `SPOTIFY_CLIENT_ID`,
   `SPOTIFY_CLIENT_SECRET`, `SPOTIFY_REDIRECT_URI` (set the redirect URI
   to `https://<your-railway-domain>/callback` - you'll get the domain in
   the next step, so come back and update this after), and
   `SPOTIFY_OWNER_ID`. Only a browser that has logged in as that account
   can use the app - anyone else who finds the URL just gets a login
   button, and logging in with any other account is refused.
3. Under **Settings > Networking**, click **Generate Domain** to get a
   public `*.up.railway.app` URL.
4. Update `SPOTIFY_REDIRECT_URI` in Railway's variables to
   `https://<that-domain>/callback`, and add the same redirect URI to the
   app in the [Spotify developer dashboard](https://developer.spotify.com/dashboard)
   (Settings > Redirect URIs) - it must match exactly.
5. Keep the service at 1 replica - job progress and the OAuth token cache
   are kept in memory/on local disk per instance, so multiple replicas
   would see inconsistent state.
6. Attach a Railway volume and mount it via `RAILWAY_VOLUME_MOUNT_PATH` (it
   already needs to exist for the playlist/token caches to survive
   redeploys - see `core/paths.py`). Saved defaults and Settings live in
   `settings.json` there too. If you turn on the daily Cascade scan,
   this same volume is what lets a pending review survive a redeploy: the
   scheduler's "last ran" marker and any pending review are written there
   too, so a restart won't cause a duplicate notification or lose a review
   you haven't gotten to yet.
   Playlist snapshots and their "last ran" marker live on the volume as
   well, so they survive redeploys.
