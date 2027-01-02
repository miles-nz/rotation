# Homepage

- [What's playing](#whats-playing)
- [About the song](#about-the-song)
- [Colours and logo](#colours-and-logo)
- [Menu](#menu)
- [Notifications](#notifications)
- [Time zone](#time-zone)
- [Full screen](#full-screen)
- [Song Facts](#song-facts)

## What's playing

The homepage shows what's playing on any of your Spotify devices, with previous,
pause and next buttons (these need Spotify Premium), or the last song you played
when nothing is.

It checks for a new song every 10 seconds while the page is on screen, or every
30 when nothing is playing, since Spotify limits how much an app can ask. In the
background it checks a third to half as often, and only updates the tab's title.

- A "(feat. X)" is left out of the title when X is already among the artists
  shown.
- Long titles, artists and albums shrink to fit, then end in "…"; click or tap
  one to see all of it.
- Hover over the year for the release date.
- On a phone the song fills the screen, and the rest is a swipe down or a tap on
  the arrow away.
- In a window at least 1000px wide, the cover is bigger, and every page is wider.

## About the song

- **Track plays**, **Track rank** and **First scrobbled** - how often you've
  scrobbled it, on any release, where that puts it among all the songs you've
  played, and when you first did. **Artist plays** and **Artist rank** are the
  same for its first artist. Equal counts share a rank. A row of buttons sets the
  plays and ranks to the last 30, 90, 180 or 365 days, or all time, and your
  choice is remembered in each browser. Requires Last.fm, and the
  [listening history](listening-history.md) to have been downloaded by another
  tool.
- **Year rank**, such as "2023 rank" - where it is in your playlist for that year,
  on any release, with 1 at the top. The year is the playlist's, not when the song
  came out. Link your playlists under **Settings > Yearly playlists**, one per
  year; only those count, this year's included. A change to an earlier year's
  playlist can take up to a day to show.
- **Listen Through** - the date it was heard, or whether it's due, skipped,
  unavailable in your country or not included, during a
  [listen-through](listen-through.md).
- **Tags** - its top three tags on Last.fm, or its artist's when it has none of
  its own, which is most songs. Kept for 30 days. Requires Last.fm.
- **Playlists** - the other playlists you own that it's in, on any release (the
  same match as [Duplicate Finder](tools.md#duplicate-finder)). **Add** puts it
  at the end of one, after a confirm step. This list comes from the daily
  snapshot and the last time the app read each playlist, so a change made in
  Spotify can take up to a day to show. The ranking playlists are refreshed at
  most every 10 minutes while you use the page.
- **Ranking** - which of your ranking playlists it's in (the ones saved on the
  [Ranking Check](tools.md#ranking-check) page). Pick another and confirm to move
  it: it's added to the bottom of that playlist, taken out of the others and
  logged in [Removal History](tools.md#removal-history). The confirm step stays
  for the song you picked it for, even once the next one starts. If the song's
  ranking has changed in the meantime, nothing is moved.

## Colours and logo

The app's own colours are neutral, apart from the near-coral dot in the logo. Every
page takes its colours from the cover of the song that's playing instead:

- **Background** - one of four designs, whichever suits the cover (see below).
  The browser works the colours out from the image itself, and keeps them pale
  (or dark, in dark mode) enough to read the text on.
- **Selected buttons and outlines** - the cover's main colour, deep in light mode
  and pale in dark mode, or the usual neutral when it has none.
- **Logo** - its dot takes one of the most saturated colours on the cover,
  whichever is least like the colours around it, or stays coral if none would
  stand out. In dark mode its lines take the main colour too, as black wouldn't
  show up. The number on the bell matches the dot.

The background is the first of these that fits:

| Background | For covers with |
| --- | --- |
| **Glass** - the cover in large squares, as if through ribbed glass | something in front of a plain background, in more than one strength of colour |
| **Waves** - its colours from top to bottom, in curved bands | any other plain background, or a top half unlike the bottom half and few hues |
| **Blocks** - its main colours, as large blurred shapes | lots of hues, or mostly flat colours |
| **Glow** - a soft gradient of its main colours | anything else |

- A dark cover on a light page gets waves or blocks instead of glass, which looks
  dull there.
- The glow is faint for a muted cover, and the page is plain for a black and white
  one. Yellow doesn't survive being darkened, so in dark mode it's a bright glow in
  the top corner instead, away from the text.
- **Settings > Album art colours** has a picture of each, from a made-up cover that
  gets it by this rule.
- The rule and its numbers are at the top of `static/art_background.js`. They were
  set by eye on 17 covers.

The colours change with the song on every page. Away from the homepage, everything
is on one mostly solid sheet, so that it's easy to read. The last colours are
remembered in each browser, for pages to open in.

The menu opens over the page on a sheet with a plain gradient of the cover's
colours, so there's no pattern behind its text, and the background shows around
it. In dark mode it's two shades of the main colour. A cover with too little
colour gets a plain sheet. Notifications have the same sheet on a phone.
To make every page neutral, turn off **Settings > Album art colours**.

**Settings > Theme** makes every page light or dark, on all your devices. System,
the default, matches each device's own light or dark mode. The full-screen view
is always dark.

**Album cover** makes the homepage light for a light cover and dark for a dark
one, changing with the song. A cover that's neither uses the device's mode. Only
the homepage changes while you're looking at it: the menu waits until it's
closed, and every other page opens in the one for the last cover and stays
that way.

The logo is at the top left of every page. Away from the homepage it's a link
back to it.

The shine on the logo goes round when you hover over it or tap it. On the homepage
it also goes round once as the page opens, and the dot of the i in the name fades to
the colour of the logo's dot and back.

The shine can also follow your phone as you tilt it: turn that on under
**Settings > Logo tilt**, on the phone itself. It's saved in that browser, and needs the app to be on https.
An iPhone asks for permission, and may forget it once the app is closed; tapping
the logo on the homepage asks again.

## Menu

The **Menu** opens over the page you're on, from any page, so closing it leaves
what you'd ticked or typed as it was. Cascade, Playlist Prepend and Album Swap
have a button that runs your saved default straight away, and **Options** to
choose something else first.

The menu's round button is at the top right of every page, with an X in the same
place to close it. On a phone it floats at the bottom left instead, and turns
into the X. **Settings** is the cog at the top of the menu, or at the bottom
right on a phone.

Settings has three tabs, **Appearance**, **Now playing** and **Schedule**, with
**Log out** under each. **Save** appears once something's been changed, and saves
all three. A new theme, or turning Album art colours on or off, shows on the
Settings page straight away as a preview. Nothing else changes until it's saved,
and leaving without saving asks first.

## The current song on other pages

The song that's playing is in the header of the menu and every page but the
homepage, on the right. Click it to go to the homepage. It's just the cover when
there isn't room to read the title, dimmed when the song's paused, and hidden when
nothing's playing. It can be up to 30 seconds behind if you skip a song, and
doesn't update in the background.

## Notifications

**Notifications** (the bell next to the menu button) lists what needs doing, with
a count on every page. On a phone, the bell is at the top right of the homepage
and isn't on other pages. It can show:

- a daily snapshot or scheduled Cascade scan that failed, with **Try again**
- songs a scheduled Cascade scan found for you to review
- songs waiting on [Scrobble Fixes](tools.md#scrobble-fixes)

Each one goes away once it's dealt with.

## Time zone

**Settings > Time zone** decides when a new year starts, for everything that uses
the current year: Playlist Filter and the other tools with a "Release year is
this year" condition, Old Songs on Repeat, Ranking Check, Playlist Overlap and
Album Swap.

It's also the time zone the daily scan and snapshot run in, so they stay at the
same hour when the clocks change. Hours set before this was added were in UTC.
Settings shows them in your time zone, and they keep running at the UTC hour until
you next save it.

On Automatic, it's the time zone of the browser you last opened the app in.

## Full screen

The button next to the bell fills the screen with the song that's playing, for a
TV or other large screen: the cover, with the logo and progress bar. It isn't on
phones.

Behind them is the homepage's background for that cover, in its dark colours and
slowly moving:

- **Waves** - each edge rolls sideways at its own speed, some left and some right.
- **Blocks** - each shape floats on a path of its own.
- **Glass** - the ribs drift, and the colours slide about behind them.

Moving the mouse speeds them up a little, and they lean towards it and are swept
along with it, then settle once it stops. Nothing moves on a device that's set to
reduce motion.

Covers that get the glow have a blurred copy of the cover instead, which drifts
and ignores the mouse. So does every cover when **Settings > Album art colours**
is off.

The close button and the pointer hide after 3 seconds and come back when the
mouse moves, and Esc closes it too. The screen stays on while it's open, where
the browser allows that. It asks Spotify for nothing extra.

On the **Settings** page:

- **Full-screen layout** - Side by side, or Edge to edge, where the cover is as
  tall as the screen.
- **Full-screen stats and facts** - whether to show, a few seconds each, your
  plays of the song and its rank, when you first played it, your plays of its
  artist (all time), and its place in your yearly playlists, with any
  [Song Facts](#song-facts) in between. Without them, or for a song that has
  none, the rest is bigger or moves to the middle.

## Song Facts

The facts shown in full screen only come from the **Song Facts** page, in the
menu, where you add them yourself, one song at a time or pasted in for several.
The app never looks any up. They show for every release of the song.

They're kept in `song_facts.json` in `DATA_DIR`, which is gitignored, so local
runs and Railway each have their own.
