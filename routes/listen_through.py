"""Listen Through.

Hear a large part of the library once, in one shuffled order. This is the
song list: pick the source playlists, tick which of a few artists' songs
to keep, and see what's left once the same song on different releases is
collapsed to one. Nothing here changes a playlist."""

from __future__ import annotations

import json

from flask import Blueprint, flash, jsonify, redirect, render_template, request, Response, session, url_for
from spotipy import Spotify

import listen_through.listing as listen_listing_module
import listen_through.run as listen_run_module
import listen_through.songs as listen_songs_module
import listen_through.store as listen_store_module
import listen_through.swaps as listen_swaps_module
import listen_through.transfer as listen_transfer_module
import listen_through.transitions as listen_transitions_module
import playlists.playlist_cache as playlist_cache_module
from spotify.spotify_client import get_authenticated_client
from web.jobs import start_job
from web.listen_through import LISTEN_PAGE_SIZE, listen_job, listen_sort_key
from web.login_check import credentials_configured, lastfm_configured, needs_spotify
from web.times import ago

bp = Blueprint("listen_through", __name__)


def _owned_playlists(sp: Spotify) -> list[dict]:
    """The playlists the user owns or collaborates on - the ones whose songs
    Spotify lets the app read - as [{"id", "name", "total"}], by name."""
    me = sp.current_user()["id"]
    playlists = []
    results = sp.current_user_playlists(limit=50)
    while results:
        for playlist in results["items"]:
            if playlist["owner"]["id"] == me or playlist.get("collaborative"):
                playlists.append(
                    {
                        "id": playlist["id"],
                        "name": playlist["name"],
                        "total": playlist_cache_module.listing_info(playlist)["total"],
                    }
                )
        results = sp.next(results) if results.get("next") else None
    return sorted(playlists, key=lambda p: p["name"].casefold())


@bp.route("/listen-through")
def page():
    if not credentials_configured():
        return render_template("listen_through.html", needs_credentials=True)
    if not lastfm_configured():
        return render_template("listen_through.html", needs_credentials=False, needs_lastfm=True)
    sp = get_authenticated_client()
    if sp is None:
        return redirect(url_for("login.login"))

    # With a listen-through under way, the setup can still be opened to
    # change the song list (then applied without losing progress). Which of
    # the two pages shows is remembered, so pages that send you back here
    # keep you in the setup while you're changing it.
    if request.args.get("setup") == "1":
        session["listen_setup"] = True
    elif request.args.get("setup") == "0":
        session.pop("listen_setup", None)
    run = listen_run_module.load()
    if run is not None and not session.get("listen_setup"):
        return _listen_run_page(run)
    run_counts = listen_run_module.progress(run)["counts"] if run is not None else None

    state = listen_store_module.load()
    pool = listen_songs_module.load_pool()
    chosen = set(state["playlist_ids"])
    playlists = [{**p, "selected": p["id"] in chosen} for p in _owned_playlists(sp)]
    built_ids = {s["id"] for s in pool["sources"]} if pool else set()
    wanted_ids = chosen | ({listen_songs_module.LIKED_SONGS_ID} if state["liked"] else set())
    current = listen_listing_module.current(pool, state) if pool else None
    return render_template(
        "listen_through.html",
        needs_credentials=False,
        needs_lastfm=False,
        playlists=playlists,
        state=state,
        pool=pool,
        sources_changed=pool is not None and built_ids != wanted_ids,
        songs=current["view"] if current else None,
        swaps=listen_swaps_module.summary([t["uri"] for t in pool["tracks"] if t["is_local"]]) if current else None,
        transitions=listen_transitions_module.summary(current["pairs"], current["chains"]) if current else None,
        pairs_built=listen_transitions_module.load() is not None,
        up_next_size=listen_run_module.UP_NEXT_SIZE,
        reviews=listen_songs_module.artist_review(pool, state) if pool else [],
        run_counts=run_counts,
    )


@bp.route("/listen-through/sources", methods=["POST"])
def sources():
    listen_store_module.set_sources(request.form.getlist("playlist_id"), "liked" in request.form)
    if request.form.get("then") == "build":
        return redirect(url_for("listen_through.build"))
    flash("Sources saved. Build the song list to read them.")
    return redirect(url_for("listen_through.page"))


@bp.route("/listen-through/build")
@needs_spotify(lastfm=True, back="listen_through.page")
def build(sp):
    if not listen_store_module.load()["playlist_ids"] and not listen_store_module.load()["liked"]:
        flash("Choose at least one source first.")
        return redirect(url_for("listen_through.page"))

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        return listen_songs_module.build_pool(sp, listen_store_module.load(), cancel_check)

    return start_job(
        listen_job,
        target,
        result_url=url_for("listen_through.job_result"),
        back_url=url_for("listen_through.page"),
        heading="Building the song list…",
        description=(
            "Reading your sources and counting plays. Nothing is changed in Spotify."
        ),
    )


@bp.route("/listen-through/job/result")
def job_result():
    result = listen_job.result
    listen_job.result = None
    if result is not None and "message" in result:
        flash(result["message"])
    elif result is not None:
        message = f"Read {result['tracks']:,} songs from {result['sources']} sources."
        if result["missing"]:
            message += f" {result['missing']} chosen playlist(s) are no longer in your library and were skipped."
        flash(message)
    return redirect(url_for("listen_through.page"))


@bp.route("/api/listen-through/artists")
def api_artists():
    pool = listen_songs_module.load_pool()
    if pool is None:
        return jsonify([])
    return jsonify(listen_songs_module.suggest_artists(pool, request.args.get("q", "")))


@bp.route("/listen-through/artists/add", methods=["POST"])
def artist_add():
    typed = request.form.get("name", "").strip()
    pool = listen_songs_module.load_pool()
    if pool is None:
        flash("Build the song list first, so there are artists to find.")
    elif not typed:
        flash("Type an artist's name.")
    elif (name := listen_songs_module.find_artist(pool, typed)) is None:
        similar = [a["name"] for a in listen_songs_module.suggest_artists(pool, typed, limit=5)]
        flash(
            f"No artist called {typed} in the song list."
            + (f" Did you mean {', '.join(similar)}?" if similar else "")
        )
    else:
        listen_store_module.add_artist(name)
        flash(f"{name} added - tick the songs to keep.")
    return redirect(url_for("listen_through.page") + "#artists")


@bp.route("/listen-through/artists/remove", methods=["POST"])
def artist_remove():
    name = request.form.get("name", "")
    listen_store_module.remove_artist(name)
    flash(f"{name} is no longer filtered - all their songs are in the list.")
    return redirect(url_for("listen_through.page") + "#artists")


@bp.route("/listen-through/picks", methods=["POST"])
def picks():
    # "shown" is every song in the form, "tick" the ones ticked - an
    # unticked box isn't submitted, so both are needed to save an untick.
    ticked = set(request.form.getlist("tick"))
    listen_store_module.set_picks({key: key in ticked for key in request.form.getlist("shown")})
    anchor = request.form.get("anchor", "artists")
    return redirect(url_for("listen_through.page") + "#" + anchor)


@bp.route("/listen-through/import", methods=["POST"])
def import_picks():
    try:
        picks = listen_songs_module.parse_picks(request.form.get("picks", ""))
    except ValueError as exc:
        flash(f"Couldn't import: {exc}")
        return redirect(url_for("listen_through.page") + "#artists")
    listen_store_module.set_picks(picks)
    pool = listen_songs_module.load_pool()
    matched = 0
    if pool is not None:
        state = listen_store_module.load()
        matched = sum(
            1 for review in listen_songs_module.artist_review(pool, state) for r in review["rows"] if r["key"] in picks
        )
    flash(
        f"Imported {len(picks)} picks ({sum(picks.values())} ticked); {matched} match songs by the artists "
        "listed below." if pool is not None else f"Imported {len(picks)} picks."
    )
    return redirect(url_for("listen_through.page") + "#artists")


@bp.route("/listen-through/export")
def export():
    data = listen_transfer_module.export()
    name = "listen-through-backup" if data["run"] else "listen-through-setup"
    return Response(
        json.dumps(data),
        mimetype="application/json",
        headers={"Content-Disposition": f"attachment; filename={name}-{data['exported_at'][:10]}.json"},
    )


@bp.route("/listen-through/restore", methods=["POST"])
def restore():
    back = redirect(url_for("listen_through.page") + "#move")
    if listen_run_module.load() is not None:
        flash("A listen-through is under way here - end it before importing over it.")
        return back
    if "confirm" not in request.form:
        flash("Tick the box to confirm replacing this copy's setup.")
        return back
    upload = request.files.get("setup")
    if upload is None or not upload.filename:
        flash("Choose the exported file first.")
        return back
    try:
        data = listen_transfer_module.parse(upload.read())
    except ValueError as exc:
        flash(f"Couldn't import: {exc}")
        return back
    c = listen_transfer_module.restore(data)
    message = (
        f"Imported {c['playlists']} playlists{' and Liked Songs' if c['liked'] else ''}, "
        f"{c['artists']} filtered artists with {c['picks']} ticks, {c['swaps']} local file suggestions "
        f"and {c['pairs']:,} transition suggestions ({c['links']:,} answered)."
    )
    if c["run"]:
        session.pop("listen_setup", None)
        listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True), min_age_seconds=0)
        flash(
            f"{message} Your listen-through is back too ({len(c['run']['songs']):,} songs, started "
            f"{ago(c['run']['started_at'])}); your progress comes from your scrobbles, and up next is being "
            "updated. Build the song list before changing it."
        )
    else:
        flash(f"{message} Build the song list to read them.")
    return redirect(url_for("listen_through.page"))


def _listen_run_page(run: dict):
    # Opening the page brings up next up to date (in the background, so the
    # page doesn't wait on Spotify; it reloads itself when that finishes).
    started_update = listen_run_module.update_in_background(lambda: get_authenticated_client(long_running=True))
    state = listen_run_module.progress(run)
    songs = run["songs"]
    last = songs[state["last"]] if state["last"] is not None else None
    up_next = [songs[i] for i in state["up_next"][:8]]
    counts = state["counts"]
    return render_template(
        "listen_through_run.html",
        run=run,
        counts=counts,
        done_share=(counts["heard"] + counts["skipped"] + counts["unavailable"]) / counts["total"] if counts["total"] else 0,
        last=last,
        last_ago=ago(state["last_at"]),
        up_next=up_next,
        up_next_total=len(state["up_next"]),
        started_ago=ago(run["started_at"]),
        updated_ago=ago(run.get("updated_at")),
        updating=started_update or listen_run_module.is_updating(),
    )


LISTEN_LISTS = {
    "songs": ("Songs in the list", "songs", "What the shuffle will draw from, one version of each song."),
    "duplicates": (
        "Duplicates removed",
        "duplicates",
        "The same song on more than one release. The album version is kept; the others are left out.",
    ),
    "held_back": (
        "Held back by the artist filter",
        "held_back",
        "Songs by a filtered artist that aren't ticked.",
    ),
    "local": (
        "Local files",
        "local",
        "Local files can't be added to a Spotify playlist. Swapping each for its Spotify version comes next; until then they aren't in the list.",
    ),
}


@bp.route("/listen-through/list/<kind>")
def song_list(kind: str):
    pool = listen_songs_module.load_pool()
    if kind not in LISTEN_LISTS or pool is None:
        return redirect(url_for("listen_through.page"))
    title, key, blurb = LISTEN_LISTS[kind]
    songs = listen_listing_module.current(pool, listen_store_module.load())["view"]

    query = request.args.get("q", "").strip().casefold()

    def matches(track: dict) -> bool:
        return query in f"{track['artists']} {track['name']} {track['album']}".casefold()

    if kind == "duplicates":
        rows = [d for d in songs["duplicates"] if not query or any(matches(t) for t in [d["kept"], *d["dropped"]])]
        rows.sort(key=lambda d: listen_sort_key(d["kept"]))
    else:
        rows = sorted((t for t in songs[key] if not query or matches(t)), key=listen_sort_key)

    pages = max(1, -(-len(rows) // LISTEN_PAGE_SIZE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    start = (page - 1) * LISTEN_PAGE_SIZE
    return render_template(
        "listen_through_list.html",
        kind=kind,
        title=title,
        blurb=blurb,
        rows=rows[start : start + LISTEN_PAGE_SIZE],
        total=len(rows),
        page=page,
        pages=pages,
        q=request.args.get("q", "").strip(),
        source_names=[s["name"] for s in pool["sources"]],
    )
