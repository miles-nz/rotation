"""Listen Through: the views of how a listen-through is going."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import Blueprint, redirect, render_template, request, url_for

import listen_through.run as listen_run_module
import listen_through.songs as listen_songs_module
import listen_through.views as listen_views_module
from web.listen_through import LISTEN_PAGE_SIZE
from web.times import ago

bp = Blueprint("listen_through_views", __name__)


@bp.route("/listen-through/skipped")
def skipped():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through.page"))
    state = listen_run_module.progress(run)
    rows = [{**run["songs"][i], "position": i + 1} for i in state["skipped"]]
    pages = max(1, -(-len(rows) // LISTEN_PAGE_SIZE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    start = (page - 1) * LISTEN_PAGE_SIZE
    return render_template(
        "listen_through_skipped.html",
        rows=rows[start : start + LISTEN_PAGE_SIZE],
        total=len(rows),
        page=page,
        pages=pages,
        put_back=len(run["put_back"]),
        marked_played=len(run.get("marked_played", {})),
        unavailable=[{**run["songs"][i], "position": i + 1} for i in state["unavailable"]],
    )


LISTEN_STATUSES = (
    ("all", "All"),
    ("heard", "Heard"),
    ("skipped", "Skipped"),
    ("unavailable", "Unavailable"),
    ("left", "Left"),
)

LISTEN_ORDER_KINDS = (
    ("ahead", "Played ahead"),
    ("back", "Went back"),
    ("again", "Played again"),
)


def _listen_page_of(rows: list, page: int | None) -> dict:
    pages = max(1, -(-len(rows) // LISTEN_PAGE_SIZE))
    page = min(max(1, page or 1), pages)
    start = (page - 1) * LISTEN_PAGE_SIZE
    return {"rows": rows[start : start + LISTEN_PAGE_SIZE], "total": len(rows), "page": page, "pages": pages}


def _listen_when(timestamp: int) -> dict:
    return {
        "when": ago(timestamp),
        "when_title": datetime.fromtimestamp(timestamp, timezone.utc).strftime("%d %b %Y %H:%M UTC"),
    }


def _listen_date(timestamp: int | None) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%d %b %Y") if timestamp else ""


def _listen_view(view: str, **context):
    return render_template("listen_through_view.html", view=view, **context)


@bp.route("/listen-through/songs")
def songs():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through.page"))
    state = listen_run_module.progress(run)
    songs = run["songs"]
    status = request.args.get("status", "all")
    if status not in dict(LISTEN_STATUSES):
        status = "all"
    query = request.args.get("q", "").strip()
    skipped, unavailable = set(state["skipped"]), set(state["unavailable"])
    up_next = set(state["up_next"])
    rows = []
    for i, song in enumerate(songs):
        heard_at = state["heard"].get(song["uri"])
        if heard_at:
            kind = "heard"
        elif i in skipped:
            kind = "skipped"
        elif i in unavailable:
            kind = "unavailable"
        else:
            kind = "left"
        if status != "all" and kind != status:
            continue
        if query and query.casefold() not in f"{song['artists']} {song['name']} {song['album']}".casefold():
            continue
        rows.append(
            {
                **song,
                "position": i + 1,
                "status": kind,
                "in_up_next": i in up_next,
                "heard_at": heard_at or 0,
                **(_listen_when(heard_at) if heard_at else {}),
            }
        )
    if status == "heard":
        rows.sort(key=lambda row: -row["heard_at"])
    shown = _listen_page_of(rows, request.args.get("page", 1, type=int))
    first_scrobbled = listen_run_module.first_scrobbled(shown["rows"])  # only the page's songs: matching is slow
    for row in shown["rows"]:
        row["first_scrobbled"] = _listen_date(first_scrobbled.get(row["uri"]))
    return _listen_view(
        "songs",
        counts=state["counts"],
        statuses=LISTEN_STATUSES,
        status=status,
        q=query,
        **shown,
    )


@bp.route("/listen-through/order")
def order():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through.page"))
    _, events = listen_run_module.activity(run)
    songs = run["songs"]
    kind = request.args.get("kind", "ahead")
    if kind not in dict(LISTEN_ORDER_KINDS):
        kind = "ahead"
    totals = {k: 0 for k, _ in LISTEN_ORDER_KINDS}
    rows = []
    for event in events["order"]:
        k = event["kind"]
        if k == "ahead" and event["ahead"] < listen_run_module.JUMP_MIN:
            continue  # in the order, give or take a few songs passed over
        totals[k] += 1
        if k == kind:
            rows.append({**songs[event["index"]], "position": event["index"] + 1, **event, **_listen_when(event["timestamp"])})
    rows.sort(key=lambda row: -row["timestamp"])
    return _listen_view(
        "order",
        kinds=LISTEN_ORDER_KINDS,
        kind=kind,
        totals=totals,
        jump_min=listen_run_module.JUMP_MIN,
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


@bp.route("/listen-through/outside")
def outside():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through.page"))
    _, events = listen_run_module.activity(run)
    query = request.args.get("q", "").strip().casefold()
    by_title: dict[str, dict] = {}
    for song in run["songs"]:
        by_title.setdefault(listen_run_module._key("", song["name"])[1], song)
    grouped: dict[tuple[str, str], dict] = {}
    for scrobble in events["outside"]:
        key = listen_run_module._key(scrobble["artist"], scrobble["name"])
        row = grouped.setdefault(key, {"artist": scrobble["artist"], "name": scrobble["name"], "plays": 0, "timestamp": 0})
        row["plays"] += 1
        if scrobble["timestamp"] >= row["timestamp"]:
            row.update(timestamp=scrobble["timestamp"], artist=scrobble["artist"], name=scrobble["name"])
    rows = []
    for row in grouped.values():
        if query and query not in f"{row['artist']} {row['name']}".casefold():
            continue
        # The same title in the list under another artist: a likely spelling difference.
        close = by_title.get(listen_run_module._key("", row["name"])[1])
        rows.append({**row, "close": close, **_listen_when(row["timestamp"])})
    rows.sort(key=lambda row: -row["timestamp"])
    return _listen_view(
        "outside",
        q=query,
        plays=sum(row["plays"] for row in rows),
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


@bp.route("/listen-through/artists")
def artists():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through.page"))
    state = listen_run_module.progress(run)
    skipped, unavailable = set(state["skipped"]), set(state["unavailable"])
    query = request.args.get("q", "").strip().casefold()
    sort = request.args.get("sort", "left")
    if sort not in ("left", "heard", "total", "name"):
        sort = "left"
    groups: dict[str, dict] = {}
    for i, song in enumerate(run["songs"]):
        names = song.get("artist_names") or [song.get("artists") or ""]
        group = groups.setdefault(
            listen_run_module._fold(names[0]),
            {"name": names[0], "total": 0, "heard": 0, "skipped": 0, "unavailable": 0, "left": 0},
        )
        group["total"] += 1
        if song["uri"] in state["heard"]:
            group["heard"] += 1
        elif i in skipped:
            group["skipped"] += 1
        elif i in unavailable:
            group["unavailable"] += 1
        else:
            group["left"] += 1
    rows = [g for g in groups.values() if not query or query in g["name"].casefold()]
    rows.sort(key=lambda g: g["name"].casefold() if sort == "name" else (-g[sort], g["name"].casefold()))
    return _listen_view(
        "artists",
        q=query,
        sort=sort,
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


LISTEN_PLAY_GROUPS = (
    ("all", "All"),
    ("in", "In order"),
    ("out", "Out of order"),
    ("outside", "Outside the list"),
)


@bp.route("/listen-through/recent")
def recent():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through.page"))
    _, events = listen_run_module.activity(run)
    plays = listen_views_module.plays(run, events)
    group = request.args.get("group", "all")
    if group not in dict(LISTEN_PLAY_GROUPS):
        group = "all"
    totals = {key: sum(1 for p in plays if key == "all" or p["group"] == key) for key, _ in LISTEN_PLAY_GROUPS}
    rows = [{**p, **_listen_when(p["timestamp"])} for p in plays if group == "all" or p["group"] == group]
    return _listen_view(
        "recent",
        groups=LISTEN_PLAY_GROUPS,
        group=group,
        totals=totals,
        jump_min=listen_run_module.JUMP_MIN,
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )


@bp.route("/listen-through/days")
def days():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through.page"))
    _, events = listen_run_module.activity(run)
    return _listen_view(
        "days",
        plays=listen_views_module.days(events),
        started_at=run["started_at"],
    )


@bp.route("/listen-through/albums")
def albums():
    run = listen_run_module.load()
    if run is None:
        return redirect(url_for("listen_through.page"))
    state = listen_run_module.progress(run)
    pool = listen_songs_module.load_pool()
    album_ids = {t["uri"]: t["album_id"] for t in pool["tracks"] if t.get("album_id")} if pool else {}
    everything = listen_views_module.albums(run, state, album_ids)
    finished = request.args.get("show") == "finished"
    sort = request.args.get("sort", "highest")
    if sort not in listen_views_module.ALBUM_SORTS:
        sort = "highest"
    query = request.args.get("q", "").strip()
    totals = {
        "progress": sum(1 for a in everything if a["share"] < 1),
        "finished": sum(1 for a in everything if a["share"] >= 1),
    }
    rows = [
        a
        for a in everything
        if (a["share"] >= 1) == finished and (not query or query.casefold() in f"{a['name']} {a['artist']}".casefold())
    ]
    rows.sort(key=listen_views_module.ALBUM_SORTS[sort][1])
    return _listen_view(
        "albums",
        sorts=[(key, label) for key, (label, _) in listen_views_module.ALBUM_SORTS.items()],
        sort=sort,
        finished=finished,
        totals=totals,
        q=query,
        **_listen_page_of(rows, request.args.get("page", 1, type=int)),
    )
