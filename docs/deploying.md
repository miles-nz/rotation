# Deploying to Railway

The app ships with a `Procfile` (`gunicorn app:app --bind 0.0.0.0:$PORT
--workers 1 --threads 8`), so Railway can build and run it with no extra config.

1. In Railway, create a new project from this GitHub repo.
2. Under **Settings > Networking**, click **Generate Domain** to get a public
   `*.up.railway.app` URL.
3. Under the service's **Variables**, add:
    - `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET`
    - `SPOTIFY_REDIRECT_URI`, set to `https://<that-domain>/callback`
    - `SPOTIFY_OWNER_ID`
    - `LASTFM_API_KEY` and `LASTFM_USERNAME`, if you use Last.fm
4. Add the same redirect URI to the app in the
   [Spotify developer dashboard](https://developer.spotify.com/dashboard)
   (Settings > Redirect URIs). It must match exactly.
5. Attach a Railway volume and mount it via `RAILWAY_VOLUME_MOUNT_PATH` (see
   [What's on the volume](#whats-on-the-volume)).
6. Keep the service at 1 replica (see [One worker, one replica](#one-worker-one-replica)).

## Who can use it

Only a browser that has logged in as the `SPOTIFY_OWNER_ID` account can use the
app. Anyone else who finds the URL just gets a login button, and logging in with
any other account is refused.

## What's on the volume

The volume needs to exist for these to survive a redeploy (see `core/paths.py`):

- the playlist and token caches
- saved defaults and Settings, in `settings.json`
- the daily Cascade scan's "last ran" marker and any pending review, so a
  restart won't cause a duplicate notification or lose a review you haven't
  gotten to yet
- playlist snapshots and their "last ran" marker

## One worker, one replica

Keep it to one worker: background jobs and their progress live in memory, so a
second worker process wouldn't see them. The threads let a slow request (like
Album Swap's suggestions) run without holding up the others.

Keep it to one replica for the same reason. Job progress and the OAuth token
cache are kept in memory or on local disk per instance, so multiple replicas
would see inconsistent state.
