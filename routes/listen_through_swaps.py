"""Listen Through: swapping local files for their Spotify versions."""

from __future__ import annotations

import hashlib

from flask import Blueprint, flash, redirect, render_template, request, url_for

import listen_through.listing as listen_listing_module
import listen_through.swaps as listen_swaps_module
from spotify.spotify_client import get_authenticated_client
from web.listen_through import listen_ready, listen_sort_key, start_listen_job
from web.login_check import lastfm_configured

bp = Blueprint("listen_through_swaps", __name__)


def _short_id(uri: str) -> str:
    return hashlib.sha1(uri.encode()).hexdigest()[:12]


@bp.route("/listen-through/swaps/find")
def find():
    ready = listen_ready()
    if not ready or not lastfm_configured() or get_authenticated_client() is None:
        return redirect(url_for("listen_through.page"))
    pool, _ = ready
    local_files = [t for t in pool["tracks"] if t["is_local"]]

    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        result = listen_swaps_module.find_proposals(sp, local_files, cancel_check)
        return {"message": (
            f"Looked up {result['searched']} local file{'s' if result['searched'] != 1 else ''}: "
            f"{result['matched']} with a Spotify version to review, {result['unmatched']} with none found."
        )}

    return start_listen_job(
        target,
        "Looking for Spotify versions…",
        "Searching Spotify for each local file. This takes a few minutes. Results are saved as it goes, so it's safe to cancel. "
        "Nothing is swapped until you approve it.",
    )


SWAP_FILTERS = {
    "undecided": "To review",
    "approved": "Approved",
    "skipped": "Left out",
    "unmatched": "No match found",
    "all": "All",
}

SWAPS_PER_PAGE = 25


@bp.route("/listen-through/swaps")
def page():
    ready = listen_ready()
    if not ready:
        return redirect(url_for("listen_through.page"))
    pool, state = ready
    view = listen_listing_module.current(pool, state)["view"]
    saved = listen_swaps_module.load()
    # Local files whose swap is approved have left the list's "local" bucket,
    # so go by the pool, not the view.
    local_files = [t for t in pool["tracks"] if t["is_local"]]

    show = request.args.get("show", "undecided")
    if show not in SWAP_FILTERS:
        show = "undecided"
    query = request.args.get("q", "").strip().casefold()
    rows = []
    for track in local_files:
        entry = saved.get(track["uri"])
        if entry is None:
            continue
        if show == "undecided" and not (entry["candidates"] and entry["decision"] is None):
            continue
        if show == "approved" and entry["decision"] != "approved":
            continue
        if show == "skipped" and entry["decision"] != "skipped":
            continue
        if show == "unmatched" and entry["candidates"]:
            continue
        if query and query not in f"{track['artists']} {track['name']} {track['album']}".casefold():
            continue
        rows.append({"id": _short_id(track["uri"]), "local": track, **entry})
    rows.sort(key=lambda r: listen_sort_key(r["local"]))

    pages = max(1, -(-len(rows) // SWAPS_PER_PAGE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    start = (page - 1) * SWAPS_PER_PAGE
    return render_template(
        "listen_through_swaps.html",
        rows=rows[start : start + SWAPS_PER_PAGE],
        total=len(rows),
        page=page,
        pages=pages,
        show=show,
        filters=SWAP_FILTERS,
        q=request.args.get("q", "").strip(),
        summary=listen_swaps_module.summary([t["uri"] for t in local_files]),
        looked_up_all=all(t["uri"] in saved for t in local_files),
        counts=view["counts"],
    )


@bp.route("/listen-through/swaps/decide", methods=["POST"])
def decide():
    saved = listen_swaps_module.load()
    by_id = {_short_id(uri): uri for uri in saved}
    decisions: dict[str, str | None] = {}
    for short_id in request.form.getlist("shown"):
        uri = by_id.get(short_id)
        if uri is None:
            continue
        choice = request.form.get(f"choice:{short_id}", "")
        entry = saved[uri]
        if request.form.get("bulk") == "close" and not choice and entry["candidates"] and entry["candidates"][0].get("close"):
            choice = entry["candidates"][0]["uri"]
        decisions[uri] = choice or None
    changed = listen_swaps_module.decide(decisions)
    flash(f"Saved {changed} change{'s' if changed != 1 else ''}.")
    return redirect(request.form.get("next") or url_for("listen_through_swaps.page"))
