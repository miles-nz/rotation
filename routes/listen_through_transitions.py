"""Listen Through: which songs run into each other, and adding songs to the list."""

from __future__ import annotations

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from spotipy import SpotifyException

import listen_through.listing as listen_listing_module
import listen_through.run as listen_run_module
import listen_through.songs as listen_songs_module
import listen_through.store as listen_store_module
import listen_through.transitions as listen_transitions_module
import playlists.playlist_cache as playlist_cache_module
import spotify.now_playing as now_playing_module
from spotify.spotify_client import get_authenticated_client
from web.listen_through import SPOTIFY_TRACK_ID, listen_ready, start_listen_job
from web.login_check import lastfm_configured

bp = Blueprint("listen_through_transitions", __name__)


@bp.route("/listen-through/transitions/find")
def find():
    ready = listen_ready()
    if not ready or not lastfm_configured() or get_authenticated_client() is None:
        return redirect(url_for("listen_through.page"))
    pool, state = ready
    songs = listen_listing_module.current(pool, state)["view"]["songs"]

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = listen_transitions_module.find_pairs(sp, songs, cancel_check)
        return {"message": (
            f"Suggested {result['both'] + result['missing']:,} transitions: {result['both']:,} between two songs "
            f"already in the list and {result['missing']:,} that would add a song."
        )}

    return start_listen_job(
        target,
        "Finding transitions…",
        "Finding neighbouring album songs and how often you've played them back to back.",
    )


TRANSITION_STATUSES = {"undecided": "To review", "join": "Joined", "split": "Not joined", "all": "All"}
TRANSITION_EVIDENCE = {"played": "Played back to back", "all": "Every neighbouring pair"}
ALBUMS_PER_PAGE = 20


@bp.route("/listen-through/transitions")
def page():
    ready = listen_ready()
    if not ready:
        return redirect(url_for("listen_through.page"))
    pool, state = ready
    current = listen_listing_module.current(pool, state)

    status = request.args.get("status", "undecided")
    status = status if status in TRANSITION_STATUSES else "undecided"
    evidence = request.args.get("evidence", "played")
    evidence = evidence if evidence in TRANSITION_EVIDENCE else "played"
    query = request.args.get("q", "").strip().casefold()
    added_uris = {t["uri"] for t in state["added"]}

    albums: dict[str, dict] = {}
    for pair in current["pairs"]:
        by_hand = pair["a"]["uri"] in added_uris or pair["b"]["uri"] in added_uris
        if evidence == "played" and not pair["together"] and not by_hand:
            continue
        if status == "undecided" and pair["answer"] is not None:
            continue
        if status in ("join", "split") and pair["answer"] != status:
            continue
        if query and query not in f"{pair['a']['artists']} {pair['album']} {pair['a']['name']} {pair['b']['name']}".casefold():
            continue
        group = albums.setdefault(
            pair["a"]["album_id"], {"album": pair["album"], "artists": pair["a"]["artists"], "pairs": [], "best": 0}
        )
        group["pairs"].append(pair)
        group["best"] = max(group["best"], pair["together"])
    groups = sorted(albums.values(), key=lambda g: (-g["best"], g["artists"].casefold(), g["album"].casefold()))
    for group in groups:
        group["pairs"].sort(key=lambda p: p["a"].get("track_number") or 0)

    pages = max(1, -(-len(groups) // ALBUMS_PER_PAGE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    start = (page - 1) * ALBUMS_PER_PAGE
    return render_template(
        "listen_through_transitions.html",
        groups=groups[start : start + ALBUMS_PER_PAGE],
        total_pairs=sum(len(g["pairs"]) for g in groups),
        total_albums=len(groups),
        page=page,
        pages=pages,
        status=status,
        evidence=evidence,
        statuses=TRANSITION_STATUSES,
        evidences=TRANSITION_EVIDENCE,
        q=request.args.get("q", "").strip(),
        added=state["added"],
        added_uris=added_uris,
        summary=listen_transitions_module.summary(current["pairs"], current["chains"]),
        pairs_built=listen_transitions_module.load() is not None,
    )


@bp.route("/listen-through/transitions/answer", methods=["POST"])
def answer():
    answers: dict[str, str | None] = {}
    for pid in request.form.getlist("shown"):
        answer = request.form.get(f"answer:{pid}", "")
        answers[pid] = answer if answer in (listen_transitions_module.JOIN, listen_transitions_module.SPLIT) else None
    listen_store_module.set_links(answers)
    flash("Saved.")
    return redirect(request.form.get("next") or url_for("listen_through_transitions.page"))


@bp.route("/listen-through/transitions/add", methods=["POST"])
def add():
    back = redirect(url_for("listen_through_transitions.page") + "#add-song")
    ready = listen_ready()
    sp = get_authenticated_client()
    if not ready:
        return redirect(url_for("listen_through.page"))
    if sp is None:
        return redirect(url_for("login.login"))
    pool, state = ready
    match = SPOTIFY_TRACK_ID.search(request.form.get("link", "").strip())
    if match is None:
        flash("Paste a Spotify song link (Share → Copy Song Link in Spotify).")
        return back
    try:
        raw = sp.track(match.group(1) or match.group(2))
    except SpotifyException:
        flash("Spotify couldn't find that song.")
        return back
    track = listen_songs_module.compact(playlist_cache_module.track_dict(raw, None))
    track["plays"] = listen_songs_module.plays_for(track, listen_songs_module.plays_index())
    label = f"{track['name']} by {track['artists']}"

    songs = listen_listing_module.current(pool, state)["view"]["songs"]
    in_list = any(t["uri"] == track["uri"] for t in songs)
    def where_is(t: dict) -> str:
        return f"track {t['track_number']} of {t['album']}" if t.get("track_number") else t["album"]

    replaced = used_listed = None
    if not in_list:
        # The same song from another release is in the list. Use whichever
        # release sits with the rest of its album in the list: the pasted
        # one (it then replaces the other) or else the one already there.
        key = listen_songs_module.song_key(track)
        other = next((t for t in songs if listen_songs_module.song_key(t) == key), None)
        if other is not None:
            fits = bool(listen_transitions_module.neighbours(track, songs))
            other_fits = bool(listen_transitions_module.neighbours(other, songs))
            if fits and not other_fits:
                replaced = other
            else:
                used_listed, track, in_list = track, dict(other), True
                label = f"{track['name']} by {track['artists']}"
    album_view = redirect(url_for("listen_through_transitions.page", status="all", evidence="all", q=track["album"]))
    if in_list and replaced is None and track["uri"] in {t["uri"] for t in state["added"]}:
        flash(f"{label} is already added - its pairs are below.")
        return album_view

    # A song already in the list is kept here too, so its pairs show in its
    # album even when they haven't been played back to back.
    pairs = listen_transitions_module.neighbours(track, songs)
    listen_store_module.add_song(track, replaces=replaced["uri"] if replaced else None)
    where = where_is(track)

    def release(t: dict, versus: dict) -> str:
        if t["album"].casefold() == versus["album"].casefold():
            total = f"{t['album_total_tracks']}-track " if t.get("album_total_tracks") else ""
            return f"the {total}release of {t['album']}"
        return t["album"]

    if replaced is not None:
        done = (
            f"Added {label} from {release(track, replaced)} (track {track['track_number']}) in place of "
            f"the copy from {release(replaced, track)}, so it sits with the rest of its album."
        )
    elif used_listed is not None:
        done = f"Your list already has {label} from {release(track, used_listed)}, so that version is used."
    elif in_list:
        done = f"{label} ({where}) was already in the song list."
    else:
        done = f"Added {label} ({where})."
    if pairs:
        others = [p["a"] if p["b"]["uri"] == track["uri"] else p["b"] for p in pairs]
        joined = " and ".join(f"{t['track_number']}. {t['name']}" for t in others)
        flash(f"{done} Its pairs with {joined} are below - join them or not.")
    else:
        flash(f"{done} Neither song next to it on that album is in the list, so there's nothing to join it to.")
    return album_view


@bp.route("/api/listen-through/search")
def api_search():
    """Spotify songs matching what's typed (or the one song a pasted link
    is), each marked "in" if it's already in the song list - or, with
    for=run, in the listen-through under way."""
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"error": "not_authenticated"}), 401
    typed = request.args.get("q", "").strip()
    if len(typed) < 2:
        return jsonify({"results": []})
    match = SPOTIFY_TRACK_ID.search(typed)
    try:
        if match is not None:
            items = [sp.track(match.group(1) or match.group(2))]
        else:
            items = sp.search(typed, type="track", limit=10)["tracks"]["items"]
    except SpotifyException:
        return jsonify({"results": [], "error": "Spotify couldn't search just now."})
    tracks = [listen_songs_module.compact(playlist_cache_module.track_dict(item, None)) for item in items if item]

    if request.args.get("for") == "run":
        run = listen_run_module.load() or {"songs": []}
        keys = {key for song in run["songs"] for key in listen_run_module._keys(song)}
        uris = {song["uri"] for song in run["songs"]}
        is_in = lambda t: t["uri"] in uris or bool(keys & set(listen_run_module._keys(t)))
    else:
        ready = listen_ready()
        songs = listen_listing_module.current(*ready)["view"]["songs"] if ready else []
        uris = {song["uri"] for song in songs}
        is_in = lambda t: t["uri"] in uris
    return jsonify(
        {
            "results": [
                {
                    "uri": t["uri"],
                    "name": t["name"],
                    "artists": t["artists"],
                    "album": t["album"],
                    "year": t.get("release_year"),
                    "track_number": t.get("track_number"),
                    "in": is_in(t),
                }
                for t in tracks
            ]
        }
    )


@bp.route("/listen-through/transitions/remove-added", methods=["POST"])
def remove_added():
    uri = request.form.get("uri", "")
    state = listen_store_module.load()
    added = next((t for t in state["added"] if t["uri"] == uri), None)
    pool = listen_songs_module.load_pool()
    if added is not None and pool is not None:
        without = {**state, "added": [t for t in state["added"] if t["uri"] != uri]}
        remaining = listen_listing_module.current(pool, without)["view"]["songs"]
        stays = any(t["uri"] == uri for t in remaining)
        key = listen_songs_module.song_key(added)
        other = None if stays else next((t for t in remaining if listen_songs_module.song_key(t) == key), None)
        listen_store_module.remove_song(uri, clear_links=not stays)
        if stays:
            flash(f"{added['name']} by {added['artists']} is in your chosen playlists, so it stays in the list.")
        elif other is not None:
            total = f"{other['album_total_tracks']}-track " if other.get("album_total_tracks") else ""
            album = f"the {total}release of {other['album']}" if other["album"].casefold() == added["album"].casefold() else other["album"]
            flash(f"{added['name']} by {added['artists']} is back to the copy from {album}.")
        else:
            flash(f"Took {added['name']} by {added['artists']} back out of the list.")
    return redirect(url_for("listen_through_transitions.page") + "#add-song")


@bp.route("/listen-through/play", methods=["POST"])
def play():
    """Plays the end of one song running into the next, on the Spotify device
    that's active, to hear whether the join works. Needs Spotify Premium."""
    ready = listen_ready()
    sp = get_authenticated_client()
    if sp is None:
        return jsonify({"ok": False, "message": "Log in with Spotify again."}), 401
    pair_id = request.form.get("pair", "")
    pair = next((p for p in (listen_listing_module.current(*ready)["pairs"] if ready else []) if p["id"] == pair_id), None)
    if pair is None:
        return jsonify({"ok": False, "message": "That pair isn't in the list any more."}), 404
    lead_in_ms = 12_000
    try:
        sp.start_playback(
            uris=[pair["a"]["uri"], pair["b"]["uri"]],
            position_ms=max(0, (pair["a"].get("duration_ms") or 0) - lead_in_ms),
        )
    except SpotifyException as exc:
        message = now_playing_module.playback_error(exc)
        return jsonify({"ok": False, "message": message}), 400
    return jsonify({"ok": True, "message": f"Playing the end of {pair['a']['name']} into {pair['b']['name']}."})
