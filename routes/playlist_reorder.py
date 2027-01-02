"""Playlist Reorder."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

import playlists.playlist_reorder as playlist_reorder_module
from spotify.spotify_client import get_authenticated_client
from web.jobs import new_job, results_gone, start_job
from web.login_check import credentials_configured, lastfm_configured, needs_spotify

bp = Blueprint("playlist_reorder", __name__)

_reorder_job = new_job("reorder", ["playlists.playlist_reorder", "playlists.playlist_cache", __name__])
_reorder_apply_job = new_job("reorder-apply", ["playlists.playlist_reorder", __name__])


def _run_playlist_reorder_scan(
    playlist_id: str, mode: str, sort_keys: list[tuple[str, str]], algorithm: str | None
):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        playlist = playlist_reorder_module.read_playlist(
            sp, playlist_id, sort_keys if mode == "sort" else None, cancel_check=cancel_check
        )
        seed = playlist_reorder_module.new_seed()
        result = {
            "playlist_id": playlist_id,
            "name": playlist["name"],
            "tracks": playlist["tracks"],
            "uris": [t["uri"] for t in playlist["tracks"]],
            "mode": mode,
            "sort_keys": sort_keys,
            "algorithm": algorithm,
            "seed": seed,
            "description": playlist_reorder_module.describe(mode, sort_keys, algorithm),
        }
        _set_reorder_proposal(result, seed)
        return result

    return target


def _set_reorder_proposal(result: dict, seed: int) -> None:
    result["seed"] = seed
    result["proposal"] = playlist_reorder_module.build_proposal(
        result["tracks"], result["mode"], result["sort_keys"], result["algorithm"], seed
    )


def _run_playlist_reorder_apply(result: dict, destination: str, new_name: str):
    def target(cancel_check):
        sp = get_authenticated_client(long_running=True, cancel_check=cancel_check)
        if destination == "in_place":
            done = playlist_reorder_module.reorder_in_place(
                sp, result["playlist_id"], result["uris"], result["proposal"], cancel_check
            )
            done = {
                "destination": "in_place",
                "playlist_id": result["playlist_id"],
                "name": result["name"],
                **done,
            }
        else:
            done = playlist_reorder_module.write_to_new_playlist(
                sp, new_name, result["tracks"], result["proposal"], cancel_check
            )
            done = {"destination": "new", "playlist_id": done["id"], **done}
        _reorder_job.result = None
        return done

    return target


def _parse_reorder_request(args) -> dict | None:
    """The scan's form values, or None if they aren't a valid request."""
    playlist_id = args.get("playlist_id")
    mode = args.get("mode")
    if not playlist_id or mode not in ("sort", "shuffle"):
        return None
    if mode == "shuffle":
        algorithm = args.get("algorithm")
        if algorithm not in playlist_reorder_module.SHUFFLE_ALGORITHMS:
            return None
        return {"playlist_id": playlist_id, "mode": mode, "sort_keys": [], "algorithm": algorithm}

    fields = args.getlist("sort_field")
    directions = args.getlist("sort_dir")
    if not fields or len(fields) != len(directions) or len(set(fields)) != len(fields):
        return None
    for field, direction in zip(fields, directions):
        if field not in playlist_reorder_module.SORT_FIELDS or direction not in ("asc", "desc"):
            return None
        if field == "plays" and not lastfm_configured():
            return None
    return {
        "playlist_id": playlist_id,
        "mode": mode,
        "sort_keys": list(zip(fields, directions)),
        "algorithm": None,
    }


@bp.route("/playlist-reorder")
def picker():
    if not credentials_configured():
        return render_template("playlist_reorder.html", needs_credentials=True)

    sp = get_authenticated_client()
    sort_fields = {
        field: info
        for field, info in playlist_reorder_module.SORT_FIELDS.items()
        if field != "plays" or lastfm_configured()
    }
    return render_template(
        "playlist_reorder.html",
        needs_credentials=False,
        logged_in=sp is not None,
        sort_fields=sort_fields,
        shuffle_algorithms=playlist_reorder_module.SHUFFLE_ALGORITHMS,
    )


@bp.route("/playlist-reorder/scan")
@needs_spotify()
def scan(sp):
    parsed = _parse_reorder_request(request.args)
    if parsed is None:
        return redirect(url_for("playlist_reorder.picker"))

    return start_job(
        _reorder_job,
        _run_playlist_reorder_scan(
            parsed["playlist_id"], parsed["mode"], parsed["sort_keys"], parsed["algorithm"]
        ),
        result_url=url_for("playlist_reorder.scan_result"),
        back_url=url_for("playlist_reorder.picker"),
        heading="Reading the playlist…",
        description="Reading the playlist, and looking up whatever the new order needs (genres, Last.fm plays). Nothing changes yet.",
    )


@bp.route("/playlist-reorder/scan/result")
@needs_spotify()
def scan_result(sp):
    result = _reorder_job.result
    if result is None:
        return results_gone("playlist_reorder.picker")

    tracks, proposal = result["tracks"], result["proposal"]
    rows = [
        {"position": position + 1, "was": original + 1, "track": tracks[original]}
        for position, original in enumerate(proposal)
    ]
    changed = proposal != list(range(len(proposal)))
    default_name = f"{result['name']} ({result['description']})"[:100]
    return render_template(
        "playlist_reorder_result.html",
        name=result["name"],
        description=result["description"],
        rows=rows,
        changed=changed,
        moves=len(playlist_reorder_module.plan_moves(proposal)) if changed else 0,
        local_count=sum(1 for t in tracks if t.get("is_local")),
        can_reroll=result["mode"] == "shuffle",
        default_name=default_name,
    )


@bp.route("/playlist-reorder/reroll", methods=["POST"])
@needs_spotify()
def reroll(sp):
    result = _reorder_job.result
    if result is None:
        return results_gone("playlist_reorder.picker")
    if result["mode"] == "shuffle":
        _set_reorder_proposal(result, playlist_reorder_module.new_seed())
    return redirect(url_for("playlist_reorder.scan_result"))


@bp.route("/playlist-reorder/apply", methods=["POST"])
@needs_spotify()
def apply(sp):
    result = _reorder_job.result
    destination = request.form.get("destination")
    new_name = (request.form.get("name") or "").strip()[:100]
    if result is None:
        return results_gone("playlist_reorder.picker")
    if destination not in ("in_place", "new") or (destination == "new" and not new_name):
        return redirect(url_for("playlist_reorder.picker"))

    return start_job(
        _reorder_apply_job,
        _run_playlist_reorder_apply(result, destination, new_name),
        result_url=url_for("playlist_reorder.apply_result"),
        back_url=url_for("playlist_reorder.picker"),
        heading="Reordering…" if destination == "in_place" else "Creating the playlist…",
        description=(
            "Moving songs into place, a few at a time. The playlist was snapshotted first, "
            "so cancelling partway leaves it half done but recoverable from Snapshots."
            if destination == "in_place"
            else "Writing the new playlist."
        ),
    )


@bp.route("/playlist-reorder/apply/result")
@needs_spotify()
def apply_result(sp):
    done = _reorder_apply_job.result
    if done is None:
        return redirect(url_for("playlist_reorder.picker"))
    return render_template("playlist_reorder_done.html", **done)
