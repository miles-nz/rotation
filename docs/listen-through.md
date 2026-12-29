# Listen Through

Hear a large part of your library once, in one shuffled order, keeping your
place as you go. Requires Last.fm (see [Setup](../README.md#setup)).

- [Choosing the songs](#choosing-the-songs)
- [Local files](#local-files)
- [Transitions](#transitions)
- [Starting](#starting)
- [How songs are counted](#how-songs-are-counted)
- [The hourly update](#the-hourly-update)
- [Views](#views)
- [Making changes part-way](#making-changes-part-way)
- [Moving and backing up](#moving-and-backing-up)
- [Where it's saved](#where-its-saved)

## Choosing the songs

Tick the playlists you own (and optionally Liked Songs) that it should draw
from, then **Save and build song list**. This reads them (ones that haven't
changed come from the saved copy) and syncs your scrobbles.

**Artists to filter**: add an artist and only the songs you tick are kept,
including songs they're a feature on, most played first. Artists you don't add
keep all their songs. Picks made somewhere else can be pasted in as JSON (song
key to true or false, keys made the same way the page makes them).

The same song on different releases is then collapsed to one. This is the same
match as [Duplicate Finder](tools.md#duplicate-finder): same artists, same title
ignoring labels like "Remastered", at nearly the same length. It keeps the album
version over a single's or a compilation's, and the earliest release over a
later edition.

The page counts how the list got to its size, with each step (held back by the
artist filter, duplicates removed, local files) open to browse and search.

## Local files

Local files can't be added to a Spotify playlist, so each one is swapped for the
Spotify version of the song. **Look for Spotify versions** searches for every
local file (a few minutes, saved as it goes). Then you review them:

- pick one of up to three suggestions
- leave the file out
- or approve every close match (same title, first artist and about the same
  length) in one go

Nothing is used until you approve it, and a local file without an approved swap
stays out of the list. An approved swap goes through the artist filter and
duplicate removal like any song.

## Transitions

Transitions keep songs that run into each other on an album together, in order,
when the list is shuffled.

**Find transitions** suggests every pair of songs that sit next to each other on
an album (the same disc, track n and n + 1), with how many times you've played
them back to back according to your scrobbles. The pairs you've actually
listened to that way come first. Confirm or reject each one, per pair or a whole
album at a time. Joined pairs that follow on from each other string together into
one run. Your answers are saved, so finding transitions again (after changing
the sources or ticks) never loses them.

▶ **Play the join** plays the last 12 seconds of the first song running into the
second, on your active Spotify device. It needs Spotify Premium and permission
to control playback, so if you logged in before this was added, you'll be asked
to log in again.

Where only one song of a pair is in the list (and you've played the two back to
back a few times), the pair is suggested too. Joining it adds the missing song
to the list; nothing is added unless you join it.

**Add a song that's missing** finds a song by name, or takes a Spotify song
link:

- The song goes into the list if it isn't already. No playlist is changed, and
  it can be taken out again.
- Its pairs with the songs either side of it on its album always show in that
  album, even under "Played back to back", to join or not.
- If the song is in the list from another release, the pasted one replaces it
  when it sits with the rest of its album there. Otherwise the listed one is
  used.

## Starting

Tick to confirm the list is final, then **Start**. This:

- shuffles the song list with each artist's songs spread apart and joined runs
  kept together. Artists go by the first one credited, so a song with a featured
  artist counts as the main artist's.
- makes a private playlist, "Listen Through: up next", with the first 500 songs.
  Play it in order with shuffle off.

The app holds the full order, since a Spotify playlist can't hold more than
10,000 songs. That playlist is the only one it changes, and the list is fixed
from then on, apart from [changes you make](#making-changes-part-way).

## How songs are counted

- **Heard** - the first time it's scrobbled after the start, from anywhere.
- **Skipped** - once 5 of the 10 songs after it have been heard. Skipped songs
  are listed and can be put back: they go to the front of up next and aren't
  counted as skipped again. If you did play one and Last.fm missed it, mark it as
  played by hand and it counts as heard from then on.
- **Unavailable** - Spotify can't play it in your market. This is checked
  against the up next playlist, and once for each skipped song. It's not skipped
  and not in up next, is listed on the Skipped page, and is checked again each
  update in case it comes back.

### Matching scrobbles to songs

Scrobbles are matched by artist and title, with accents, punctuation and spacing
ignored ("Andres" is "Andrés", "L.A.B." is "l.a.b").

A scrobble with no exact match is matched again more loosely:

- the title's words, in the same order, with a trailing "(Radio Edit)", "(Single
  Version)" or "(Album Version)" ignored
- by an artist whose name is within the other's ("Hall & Oates" is "Daryl Hall &
  John Oates")

When a song is in the order twice, the copy still coming up gets the credit, not
one already passed over. When every copy named exactly like a scrobble has been
heard, the same song under a looser name (an album version and its "- Radio
Edit") takes the play.

## The hourly update

Every hour, and when you open the page, the scrobbles are synced and up next is
brought up to date: heard and skipped songs come out and it's topped back up to
500, never splitting a joined run. When the songs it keeps are already in order,
it only takes songs out and puts new ones in, so the song playing isn't
disturbed.

## Views

The page shows where to start next, the last song you listened to, and how many
songs are heard, skipped and left. Links under **Look closer** open more views,
each 100 rows to a page:

- **Songs** - every song with its status and the date it was first scrobbled on
  Last.fm, newest heard first, filterable and searchable.
- **Out of order** - songs played 10 or more songs ahead of the next one due,
  skipped songs you went back to, and repeats.
- **Outside the list** - what you've played since the start that isn't in the
  order, with the nearest title in the list. It's a quick way to spot a name
  Last.fm wrote differently.
- **Artists** - heard, skipped and left per first artist.
- **Skipped** - skipped and unavailable songs.
- **Recent plays** - every play since the start, newest first, marked *in
  order*, *out of order* (played ahead, gone back to or repeated) or *outside
  the list*.
- **Per day** - songs heard and other plays each day, in the browser's timezone.
- **Albums** - albums with something heard, by the share of the album's songs in
  the order heard. Sort by highest or lowest %, fewest left, most heard, most
  recent or name. Albums with nothing heard are left out, and finished albums
  are on their own tab.

## Making changes part-way

- **Add a song** puts a song found by name (or link) in at a random place among
  the songs still to come, leaving the rest of the order and your progress as
  they are.
- **Change the song list** opens the setup again. Change sources, artist ticks,
  local files or transitions, then **Apply changes** keeps every song heard or
  skipped so far and reshuffles everything still to come from the list as it now
  is, so nothing ever needs a restart.
- **End this listen-through** forgets the order and progress (the playlist is
  left) so you can choose songs and start again.

## Moving and backing up

Each copy of the app keeps its own setup. **Move this setup to another copy**
downloads the sources, artist ticks, local file and transition suggestions and
answers as one file, which the other copy imports.

During a listen-through the file includes it too (**Download a backup** on its
page). If a copy loses the listen-through, importing the file brings the order
back, and progress comes back from your scrobbles.

## Where it's saved

These are kept with the app's data, so they're the same from every device. All
are gitignored.

| File | Holds |
|---|---|
| `listen_through.json` | Your choices |
| `listen_through_pool.json` | The song list |
| `listen_through_swaps.json` | Local file swaps |
| `listen_through_pairs.json` | Transition suggestions |
| `listen_through_run.json` | The shuffled order, once started |
