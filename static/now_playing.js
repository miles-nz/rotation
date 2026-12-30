// The homepage: what's playing on Spotify, and what Rotation knows about it.
//
// Asks what's playing every few seconds while the page is on screen, moving
// the progress bar itself in between. Spotify limits how much an app may ask
// in total, so it asks less often when nothing's playing or the page is in
// the background, where only the tab's title is kept up to date.
(() => {
    const root = document.getElementById("now-playing");
    const urls = root.dataset;
    const el = (name) => root.querySelector(`[data-np="${name}"]`);

    const POLL_PLAYING = 10000;
    const POLL_IDLE = 30000;
    const POLL_FAILED = 30000;
    const POLL_HIDDEN_PLAYING = 30000;
    const POLL_HIDDEN_IDLE = 60000;
    const COVER_WAIT = 2000; // ms a new song waits for its cover, to change with the theme
    const MAX_CHIPS = 6;
    const MAX_DETAIL_RETRIES = 10;
    // Filled in and outlined 3 thick, which rounds the corners.
    const PLAY_ICON = "M8.3 5.75 18.04 12 8.3 18.25z";
    const PAUSE_ICON = "M6.7 6.6a1.1 1.1 0 0 1 2.2 0v10.8a1.1 1.1 0 0 1-2.2 0zM15.1 6.6a1.1 1.1 0 0 1 2.2 0v10.8a1.1 1.1 0 0 1-2.2 0z";

    let state = null; // the last answer from the state url
    let stateAt = 0; // when it arrived, to work out progress since
    let details = null; // about state.track, once they've loaded
    let pollTimer = null;
    let detailsTimer = null;
    let pollNumber = 0; // so a slow answer can't replace a newer one
    let changing = false; // a playback button is waiting on Spotify
    let showAllPlaylists = false;
    let colouredBy = null; // the cover the background's colours came from
    let drawShape = null; // draws that cover's background, if it isn't the glow
    let themeWanted = null; // that cover's, for the Album cover theme

    // Changes picked but not confirmed. Each belongs to the song it was picked
    // for and stays until it's confirmed or cancelled, even once another song
    // is playing: {uri, kind: "rank" | "add", text, confirm, url, fields, tierId}
    let pending = [];

    // --- Talking to the app ---

    async function ask(url, options) {
        let resp;
        try {
            resp = await fetch(url, options);
        } catch {
            throw new Error("Couldn't reach rotation. Check your connection.");
        }
        if (resp.status === 401) {
            location.reload(); // the homepage shows the login button
            return new Promise(() => {});
        }
        const body = await resp.json().catch(() => ({}));
        if (!resp.ok) {
            const error = new Error(body.error || "Something went wrong. Try again.");
            error.status = resp.status;
            throw error;
        }
        return body;
    }

    const send = (url, fields) => ask(url, { method: "POST", body: new URLSearchParams(fields) });

    function say(text, isError, where = "message") {
        const message = el(where);
        message.textContent = text;
        message.classList.toggle("error", !!isError);
    }

    // About a ranking or playlist change: shown down by the confirm step.
    const sayChange = (text, isError) => say(text, isError, "change-message");

    // --- Playback ---

    function schedule(delay) {
        clearTimeout(pollTimer);
        pollTimer = setTimeout(poll, delay);
    }

    function progressNow() {
        const gone = state.status === "playing" ? Date.now() - stateAt : 0;
        return Math.min(state.progress_ms + gone, state.track.duration_ms || Infinity);
    }

    async function poll() {
        clearTimeout(pollTimer);
        const number = ++pollNumber;
        try {
            const next = await ask(urls.stateUrl);
            if (number !== pollNumber) return;
            const failed = el("message").dataset.from === "poll";
            if (failed) say("");
            delete el("message").dataset.from;
            if (document.hidden) {
                // Coming back to the page asks again and shows the rest.
                showTitle(next);
                scheduleNext(next);
            } else {
                const arrived = Date.now();
                const theme = await themeFor(next.track);
                if (number !== pollNumber) return;
                // The song changes along with the theme, not before it.
                // Pressing a button meanwhile asks again, which replaces this.
                if (theme && !menuOpen()) await coverTheme.show(theme, fullScreenClosed(), () => show(next, arrived), () => number === pollNumber);
                else await show(next, arrived);
                if (number === pollNumber) scheduleNext(next);
            }
        } catch (error) {
            if (number !== pollNumber) return;
            say(error.message, true);
            el("message").dataset.from = "poll";
            schedule(POLL_FAILED);
        }
    }

    // The Album cover theme for a song that's about to be shown, once its cover
    // is ready to be. Null if there isn't one, or the cover's slow to load: then
    // showColours changes the theme when it can.
    async function themeFor(track) {
        const url = track && track.image_url;
        if (typeof coverTheme === "undefined" || !url || url === colouredBy) return null;
        const art = new Image();
        art.src = url;
        const ready = Promise.all([artColours(url), art.decode().catch(() => {})]);
        const [found] = await Promise.race([ready, new Promise((resolve) => setTimeout(resolve, COVER_WAIT, []))]);
        return found ? found.theme : null;
    }

    // Returns a promise for when the cover's colours are shown too.
    function show(next, arrived) {
        const songBefore = state && state.track && state.track.uri;
        state = next;
        stateAt = arrived;
        const track = state.track;

        el("empty").hidden = !!track;
        el("song").hidden = !track;
        if (!track) {
            el("empty").textContent =
                state.status === "unknown"
                    ? "Spotify is playing something it doesn't name, like an advert."
                    : "Nothing's playing. Start a song in Spotify and it'll show up here.";
        }
        fullScreen.setSong(track || null, el("empty").textContent);
        if (track && track.uri !== songBefore) showTrack(track);
        const coloured = showColours(track && track.image_url);
        el("more").hidden = !track || track.kind !== "song";
        if (!track || track.kind !== "song") {
            clearTimeout(detailsTimer);
            details = null;
            el("facts").hidden = true;
        } else if (track.uri !== songBefore) {
            details = null;
            showAllPlaylists = false;
            closePicker();
            el("facts").hidden = true;
            loadDetails(track.uri, 0);
            loadTags(track.uri, 0);
        }
        showPlayer();
        renderPending();
        return coloured;
    }

    function scheduleNext({ status, track, progress_ms }) {
        const active = status === "playing" || status === "unknown";
        const [whenPlaying, whenIdle] = document.hidden ? [POLL_HIDDEN_PLAYING, POLL_HIDDEN_IDLE] : [POLL_PLAYING, POLL_IDLE];
        let delay = active ? whenPlaying : whenIdle;
        if (status === "playing" && track.duration_ms) {
            // Look again just after the song should have ended.
            delay = Math.min(delay, Math.max(1000, track.duration_ms - progress_ms + 800));
        }
        schedule(delay);
    }

    function showTitle({ status, track }) {
        document.title = status === "playing" ? `${track.name} - rotation` : "rotation";
    }

    // Sizes to try for each line of text, as [rem, lines], until one holds all
    // of it. Past the last it's cut short with an ellipsis, and a click or tap
    // shows the rest.
    function fit(name, sizes) {
        const text = el(name);
        text.classList.remove("whole");
        let fits = false;
        let used;
        for (const [size, lines] of sizes) {
            text.style.fontSize = `${size}rem`;
            text.style.webkitLineClamp = used = lines;
            fits = text.scrollHeight <= text.clientHeight + 1;
            if (fits) break;
        }
        text.classList.toggle("cut", !fits);
        return used;
    }

    // Beside the cover there's room for one of the title and artists to take
    // two lines. On a phone they're under it, and both can.
    const phone = matchMedia("(max-width: 600px)");

    function fitText() {
        const lines = fit("name", phone.matches ? [[1.7, 2], [1.5, 2], [1.3, 2]] : [[1.9, 1], [1.6, 2], [1.45, 2], [1.3, 2]]);
        const roomy = phone.matches || lines === 1;
        fit("artists", roomy ? [[1.25, 1], [1.15, 2]] : [[1.25, 1], [1.15, 1], [1, 1]]);
        fit("album", [[0.95, 1]]);
    }

    for (const name of ["name", "artists", "album"]) {
        el(name).addEventListener("click", () => {
            if (el(name).classList.contains("cut")) el(name).classList.toggle("whole");
        });
    }
    // Open on the song after a reload, not where the page was left. (Don't
    // scroll up on load instead: iOS fights it, and the page flickers.)
    history.scrollRestoration = "manual";

    // On a phone, the arrow at the bottom of the first screen.
    el("more").addEventListener("click", () => {
        const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
        el("about").scrollIntoView({ behavior: still ? "auto" : "smooth" });
    });

    let fittedWidth = 0;
    new ResizeObserver(([entry]) => {
        if (entry.contentRect.width === fittedWidth) return; // only taller
        fittedWidth = entry.contentRect.width;
        fitText();
    }).observe(el("text"));

    function showTrack(track) {
        el("name").textContent = track.title;
        el("name").title = track.name;
        el("artists").textContent = el("artists").title = track.artists;
        el("album").textContent = el("album").title = track.album || "";
        el("year").firstElementChild.textContent = track.year || "";
        const released = releaseDate(track.release_date);
        if (released) el("year").dataset.date = released;
        else delete el("year").dataset.date;
        const art = el("art");
        art.hidden = !track.image_url;
        if (track.image_url) art.src = track.image_url;
        else art.removeAttribute("src");
        fitText();
    }

    // The cover's colours behind the page, on selected buttons and in the logo, or a plain page without a cover.
    // They're set on the body because the menu and notifications, outside this page, use them too.
    // Turned off in Settings, the page has no .np-glow to colour.
    async function showColours(imageUrl) {
        const hasGlow = !!root.querySelector(".np-glow");
        const followsCover = typeof coverTheme !== "undefined"; // only loaded for that theme
        if (!(hasGlow || followsCover) || imageUrl === colouredBy) return;
        colouredBy = imageUrl;
        const found = imageUrl ? await artColours(imageUrl) : null;
        if (colouredBy !== imageUrl) return; // another song has started since
        if (followsCover && found) {
            // Without a cover to go by, it stays as it is.
            themeWanted = found.theme;
            showTheme();
        }
        if (!hasGlow) return;
        const colours = found && found.light ? found : null; // not every cover has enough for the glow
        const shape = found && artBackground(found.pixels); // instead of the glow
        const [shown, next] = [...root.querySelectorAll(".np-glow")].sort((a) => (a.classList.contains("on") ? -1 : 1));
        if (colours) {
            for (const mode of ["light", "dark"]) {
                colours[mode].forEach((colour, i) => next.style.setProperty(`--${mode}-${i + 1}`, colour));
            }
            // Only dark mode uses this.
            [0, 1].forEach((i) => next.style.setProperty(`--glow-${i + 1}`, colours.glow ? colours.glow[i] : "transparent"));
        }
        drawShape = shape;
        for (const mode of ["light", "dark"]) next.classList.toggle(`shaped-${mode}`, !!shape && shape.kind[mode] !== "glow");
        next.replaceChildren();
        if (colours || shape) next.classList.add("on");
        shown.classList.remove("on");
        fillShape();
        const { button = {} } = colours || {};
        const dot = (found && found.dot) || {};
        const onDot = (found && found.onDot) || {};
        // The menu's sheet, in two different colours if the cover has them. The last dark one is its main colour.
        const { light = [], dark = [] } = colours || {};
        const onBody = {
            "--pick-light": button.light,
            "--pick-dark": button.dark,
            "--dot-light": dot.light,
            "--dot-dark": dot.dark,
            "--on-dot-light": onDot.light,
            "--on-dot-dark": onDot.dark,
            "--sheet-light-1": light[0],
            "--sheet-light-2": light[2] === light[0] ? light[1] : light[2],
            "--sheet-dark": dark[2],
        };
        for (const [name, colour] of Object.entries(onBody)) {
            if (colour) document.body.style.setProperty(name, colour);
            else document.body.style.removeProperty(name);
        }
        document.body.classList.toggle("tinted", !!(colours || shape));
    }

    // Drawn for both modes, so the page's styles can show whichever it's in.
    function fillShape() {
        if (!drawShape) return;
        root.querySelector(".np-glow.on").innerHTML = ["light", "dark"]
            .map((mode) => `<div class="np-${mode}">${drawShape(mode, innerWidth, innerHeight)}</div>`)
            .join("");
    }

    // They stretch with the window, then are drawn again to fit it.
    let resizeTimer = null;
    window.addEventListener("resize", () => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(fillShape, 200);
    });

    const menuOpen = () => document.documentElement.classList.contains("menu-open");
    const fullScreenClosed = () => document.getElementById("full-screen").hidden;

    // Not while the menu covers the page: that shouldn't change as it's read.
    function showTheme() {
        if (!themeWanted || menuOpen()) return;
        coverTheme.show(themeWanted, fullScreenClosed());
    }
    document.addEventListener("panel-closed", showTheme);

    function showPlayer() {
        showTitle(state);
        const track = state.track;
        if (!track) return;
        const live = state.status !== "last";
        if (!live) fullScreen.setProgress();
        const playing = state.status === "playing";
        const where = state.device ? ` on ${state.device}` : "";
        el("status").textContent = live
            ? (playing ? "Playing" : "Paused") + where
            : state.played_at
              ? "Last played " + ago(new Date(state.played_at))
              : "Last played";
        el("player").hidden = !live;
        const toggle = root.querySelector('[data-action="toggle"]');
        toggle.setAttribute("aria-label", playing ? "Pause" : "Play");
        el("toggle-icon").setAttribute("d", playing ? PAUSE_ICON : PLAY_ICON);
        tick();
    }

    function tick() {
        if (!state || !state.track || state.status === "last") return;
        const at = progressNow();
        const length = state.track.duration_ms;
        el("elapsed").textContent = clock(at);
        el("length").textContent = length ? clock(length) : "";
        el("bar").style.width = length ? `${(at / length) * 100}%` : "0";
        fullScreen.setProgress(clock(at), length ? clock(length) : "", length ? at / length : 0);
    }

    root.querySelectorAll("[data-action]").forEach((button) =>
        button.addEventListener("click", async () => {
            if (changing || !state || !state.track) return;
            changing = true;
            clearTimeout(pollTimer);
            pollNumber++; // ignore an answer from before the press
            let action = button.dataset.action;
            if (action === "toggle") {
                action = state.status === "playing" ? "pause" : "play";
                state = { ...state, progress_ms: progressNow(), status: action === "play" ? "playing" : "paused" };
                stateAt = Date.now();
                showPlayer();
            }
            say("");
            sayChange("");
            try {
                await send(urls.controlUrl, { action });
                schedule(700); // Spotify takes a moment to report the change
            } catch (error) {
                say(error.message, true);
                schedule(300);
            } finally {
                changing = false;
            }
        })
    );

    // --- About the song ---

    async function loadDetails(uri, attempt) {
        clearTimeout(detailsTimer);
        const stillShown = () => state && state.track && state.track.uri === uri;
        try {
            const next = await ask(`${urls.songUrl}?uri=${encodeURIComponent(uri)}`);
            if (!stillShown()) return;
            details = next;
            renderDetails();
            fullScreen.setDetails(details);
            // The ranking playlists or plays are being brought up to date.
            if (next.updating && attempt < MAX_DETAIL_RETRIES) {
                detailsTimer = setTimeout(() => loadDetails(uri, attempt + 1), 3000);
            }
        } catch (error) {
            if (!stillShown()) return;
            if (error.status === 404 && attempt < 2) {
                // The app restarted: asking what's playing makes it known again.
                await poll();
                detailsTimer = setTimeout(() => loadDetails(uri, attempt + 1), 500);
                return;
            }
            say(error.message, true);
        }
    }

    // Last.fm can be slow, so tags come separately from the rest. Their row
    // keeps its place meanwhile, and goes if there are none.
    async function loadTags(uri, attempt) {
        const row = el("tags-row");
        row.hidden = !urls.tagsUrl;
        if (row.hidden) return;
        if (!attempt) el("tags").replaceChildren("Loading…");
        const stillShown = () => state && state.track && state.track.uri === uri;
        let tags = [];
        try {
            tags = (await ask(`${urls.tagsUrl}?uri=${encodeURIComponent(uri)}`)).tags;
        } catch (error) {
            if (error.status === 404 && attempt < 2) {
                // The app restarted: loadDetails is making the song known again.
                setTimeout(() => stillShown() && loadTags(uri, attempt + 1), 2000);
                return;
            }
        }
        if (!stillShown()) return;
        row.hidden = !tags.length;
        el("tags").replaceChildren(...tags.map(chip));
    }

    function chip(text) {
        const span = document.createElement("span");
        span.className = "np-chip";
        span.textContent = text;
        return span;
    }

    function renderDetails() {
        el("facts").hidden = false;

        const { plays, listen_through: listen, year_ranks: yearRanks } = details;
        el("stats").hidden = !plays && !listen && !yearRanks.length;
        el("stats").querySelectorAll("[data-plays]").forEach((stat) => (stat.hidden = !plays));
        el("periods").hidden = !plays;
        if (plays) {
            renderPlays();
            el("first-scrobbled").textContent = plays.first ? fullDate(plays.first) : "–";
        }
        el("listen-stat").hidden = !listen;
        if (listen) {
            el("listen").textContent = {
                heard: () => `Heard ${shortDate(listen.at)}`,
                skipped: () => "Skipped",
                unavailable: () => "Unavailable",
                due: () => "Due",
                outside: () => "Not included",
            }[listen.status]();
        }
        el("stats").querySelectorAll("[data-year]").forEach((stat) => stat.remove());
        el("stats").append(...yearRanks.map(yearRankStat));

        renderPlaylists();
        renderRanking();
    }

    // Where the song is in one of your yearly playlists.
    function yearRankStat({ year, position, total }) {
        const stat = document.createElement("div");
        stat.dataset.year = year;
        const label = document.createElement("dt");
        label.textContent = `${year} rank`;
        const value = document.createElement("dd");
        value.textContent = `#${position.toLocaleString()} of ${total.toLocaleString()}`;
        stat.append(label, value);
        return stat;
    }

    // Every period comes with the song, so changing it needs no request.
    function renderPlays() {
        const plays = details.plays.periods[period];
        const rank = (n) => (n ? `#${n.toLocaleString()}` : "–");
        el("plays").textContent = plays.count.toLocaleString();
        el("play-rank").textContent = rank(plays.rank);
        el("artist-plays").textContent = plays.artist_count.toLocaleString();
        el("artist-rank").textContent = rank(plays.artist_rank);
    }

    // Kept in this browser for next time. Storage can be turned off, and then
    // it lasts as long as the page.
    const PERIOD_KEY = "now-playing-period";
    const segments = el("segments");
    const periodButtons = [...segments.querySelectorAll("button")];
    let period = "all";
    function setPeriod(value) {
        period = value;
        periodButtons.forEach((b) => b.setAttribute("aria-pressed", b.dataset.period === value));
        if (details && details.plays) renderPlays();
    }
    const periodIndex = () => periodButtons.findIndex((b) => b.dataset.period === period);
    const moveThumb = (at) => segments.style.setProperty("--at", at);
    function savePeriod() {
        try {
            localStorage.setItem(PERIOD_KEY, period);
        } catch {}
    }
    try {
        const saved = localStorage.getItem(PERIOD_KEY);
        if (periodButtons.some((b) => b.dataset.period === saved)) setPeriod(saved);
    } catch {}
    moveThumb(periodIndex());

    // Dragging the thumb changes the period as it goes. It keeps its place under
    // the finger, or glides to it if the drag starts on another period.
    const DRAG_AFTER = 5; // pixels, so a tap that wobbles is still a tap
    const GLIDE_MS = 180;
    let drag = null;
    let dragged = false;
    segments.addEventListener("pointerdown", (e) => {
        if (!e.isPrimary || e.button !== 0) return;
        dragged = false;
        const { left, width } = periodButtons[0].getBoundingClientRect();
        const along = (x) => (x - left) / width - 0.5;
        const offset = along(e.clientX) - periodIndex();
        drag = { id: e.pointerId, x: e.clientX, along, width, offset, onThumb: Math.abs(offset) <= 0.5, apart: 1, from: period };
    });
    // apart: how much of the way the thumb still is from where it's going.
    function placeThumb(apart) {
        const at = Math.min(Math.max(drag.along(drag.x) - drag.offset * apart, 0), periodButtons.length - 1);
        moveThumb(at);
        const { period: nearest } = periodButtons[Math.round(at)].dataset;
        if (nearest !== period) setPeriod(nearest);
    }
    function glide(started, now) {
        if (!drag || drag.id !== started.id || drag.onThumb) return;
        const left = Math.max(0, 1 - (now - started.at) / GLIDE_MS);
        drag.apart = left ** 2;
        placeThumb(drag.apart);
        if (left) requestAnimationFrame((next) => glide(started, next));
    }
    // On the window, for a quick drag that leaves before it has moved in here.
    window.addEventListener("pointermove", (e) => {
        if (!drag || e.pointerId !== drag.id) return;
        if (!dragged) {
            const moved = e.clientX - drag.x;
            if (Math.abs(moved) < DRAG_AFTER) return;
            dragged = true;
            // Starts from where the thumb is, not that many pixels along.
            drag.offset += (Math.sign(moved) * DRAG_AFTER) / drag.width;
            segments.setPointerCapture(e.pointerId);
            segments.classList.add("dragging");
            const started = { id: drag.id, at: performance.now() };
            if (!drag.onThumb) requestAnimationFrame((now) => glide(started, now));
        }
        drag.x = e.clientX;
        placeThumb(drag.apart);
    });
    function endDrag(e) {
        if (!drag || e.pointerId !== drag.id) return;
        // Cancelled when the browser takes over, such as to scroll the page.
        if (dragged && e.type === "pointercancel") setPeriod(drag.from);
        // Let go of before the thumb got there: it's the finger that counts.
        else if (dragged && !drag.onThumb) placeThumb(0);
        drag = null;
        if (!dragged) return;
        segments.classList.remove("dragging");
        moveThumb(periodIndex());
        savePeriod();
    }
    window.addEventListener("pointerup", endDrag);
    window.addEventListener("pointercancel", endDrag);
    periodButtons.forEach((button) =>
        button.addEventListener("click", (e) => {
            // The click at the end of a drag. From the keyboard, detail is 0.
            if (dragged && e.detail) return;
            setPeriod(button.dataset.period);
            moveThumb(periodIndex());
            savePeriod();
        }),
    );

    function renderPlaylists() {
        const list = details.playlists;
        const box = el("playlists");
        box.replaceChildren();
        box.classList.toggle("all", showAllPlaylists);
        if (list === null) {
            box.append("Shown after the first daily snapshot");
        } else if (!list.length) {
            box.append("None");
        } else {
            const shown = showAllPlaylists ? list : list.slice(0, MAX_CHIPS);
            box.append(...shown.map((p) => chip(p.name)));
            if (shown.length < list.length) {
                const more = document.createElement("button");
                more.type = "button";
                more.textContent = `${list.length - shown.length} more`;
                more.addEventListener("click", () => {
                    showAllPlaylists = true;
                    renderPlaylists();
                    el("add").focus();
                });
                box.append(more);
            }
        }
        el("add").hidden = details.is_local;
    }

    const pendingRank = (uri) => pending.find((p) => p.uri === uri && p.kind === "rank");

    function renderRanking() {
        const ranking = details.ranking;
        el("ranking-setup").hidden = !!ranking;
        el("ranks").hidden = !ranking;
        if (!ranking) return;
        el("ranking-label").textContent = ranking.ready ? "Ranking" : "Ranking (loading…)";
        const picked = pendingRank(details.uri);
        const focused = el("ranks").contains(document.activeElement) ? document.activeElement.dataset.tier : null;
        el("ranks").replaceChildren(
            ...ranking.tiers.map((tier, i) => {
                const button = document.createElement("button");
                const isCurrent = ranking.current.includes(tier.id);
                const isPicked = !!picked && picked.tierId === tier.id;
                button.type = "button";
                button.textContent = i + 1;
                button.title = tier.name;
                button.dataset.tier = tier.id;
                button.classList.toggle("current", isCurrent);
                button.classList.toggle("picked", isPicked);
                button.setAttribute("aria-label", tier.name + (isCurrent ? ", current ranking" : ""));
                button.setAttribute("aria-pressed", picked ? isPicked : isCurrent);
                button.disabled = !ranking.ready || details.is_local || !!(picked && picked.sending);
                button.addEventListener("click", () => pickRank(tier));
                return button;
            })
        );
        if (focused) {
            const again = [...el("ranks").children].find((b) => b.dataset.tier === focused);
            if (again) again.focus();
        }
    }

    // --- Changes, each confirmed before it's sent ---

    function pickRank(tier) {
        const { uri, ranking } = details;
        const name = state.track.name;
        pending = pending.filter((p) => !(p.uri === uri && p.kind === "rank"));
        const from = ranking.tiers.filter((t) => ranking.current.includes(t.id));
        const onlyHere = from.length === 1 && from[0].id === tier.id;
        if (!onlyHere) {
            const names = from.map((t) => t.name).join(" and ");
            const isKeep = from.some((t) => t.id === tier.id);
            pending.push({
                uri,
                kind: "rank",
                tierId: tier.id,
                text: !from.length
                    ? `Add ${name} to ${tier.name}?`
                    : isKeep
                      ? `Keep ${name} only in ${tier.name}, out of ${names}?`
                      : `Move ${name} from ${names} to ${tier.name}?`,
                confirm: !from.length ? "Add" : isKeep ? "Keep" : "Move",
                url: urls.rankUrl,
                fields: [["uri", uri], ["tier_id", tier.id], ...from.map((t) => ["shown_id", t.id])],
            });
        }
        sayChange("");
        renderRanking();
        renderPending();
        showPending();
    }

    // The confirm step sits under the last row, which can be at the very
    // bottom of the screen, or under a phone's menu button. Not scrollIntoView, as
    // iOS leaves out scroll-margin. The wait is for the page to stop snapping,
    // which it does on a phone while there is one.
    function showPending() {
        requestAnimationFrame(() =>
            requestAnimationFrame(() => {
                const card = el("pending").lastElementChild;
                if (!card) return;
                const button = document.querySelector(".menu-float");
                // It's hidden on a wide screen.
                const floor = button && button.offsetHeight ? button.getBoundingClientRect().top : window.innerHeight;
                const under = card.getBoundingClientRect().bottom + 12 - floor;
                if (under > 0) window.scrollBy(0, under);
            }),
        );
    }

    function drop(change) {
        pending = pending.filter((p) => p !== change);
        renderPending();
        if (details) renderRanking();
    }

    async function confirmChange(change) {
        change.sending = true;
        renderPending();
        if (details) renderRanking();
        try {
            const done = await send(change.url, change.fields);
            sayChange(done.message);
        } catch (error) {
            sayChange(error.message, true);
        }
        drop(change);
        if (details && details.uri === change.uri) loadDetails(change.uri, 0);
    }

    function renderPending() {
        const box = el("pending");
        // Only rebuilt when something changed, so a poll doesn't take the
        // focus off a button that's about to be pressed.
        const key = JSON.stringify(pending.map((p) => [p.text, !!p.sending]));
        if (box.dataset.key === key) return;
        box.dataset.key = key;
        box.replaceChildren(
            ...pending.map((change) => {
                const card = document.createElement("div");
                card.className = "np-pending";
                card.setAttribute("role", "group");
                const text = document.createElement("p");
                text.textContent = change.text;
                const buttons = document.createElement("div");
                const confirm = document.createElement("button");
                confirm.type = "button";
                confirm.className = "confirm";
                confirm.textContent = change.sending ? "Saving…" : change.confirm;
                confirm.addEventListener("click", () => confirmChange(change));
                const cancel = document.createElement("button");
                cancel.type = "button";
                cancel.textContent = "Cancel";
                cancel.addEventListener("click", () => drop(change));
                confirm.disabled = cancel.disabled = !!change.sending;
                buttons.append(confirm, cancel);
                card.append(text, buttons);
                return card;
            })
        );
    }

    // --- Adding to a playlist ---

    const picker = el("picker");
    const combo = setupCombo(picker.querySelector(".combo-input"), picker.querySelector(".combo-panel"));

    function closePicker() {
        picker.hidden = true;
        el("add").setAttribute("aria-expanded", "false");
        combo.setValue(null, null);
    }

    el("add").addEventListener("click", async () => {
        if (!picker.hidden) {
            closePicker();
            return;
        }
        try {
            await fetchPlaylists(urls.playlistsUrl, urls.loginUrl);
        } catch {
            sayChange("Couldn't load your playlists. Try again.", true);
            return;
        }
        picker.hidden = false;
        el("add").setAttribute("aria-expanded", "true");
        picker.querySelector("input").focus();
    });

    el("picker-done").addEventListener("click", () => {
        const playlist = combo.getValue();
        if (!playlist.id) {
            sayChange("Pick a playlist first.", true);
            return;
        }
        const { uri, name } = state.track;
        pending = pending.filter((p) => !(p.uri === uri && p.kind === "add"));
        pending.push({
            uri,
            kind: "add",
            text: `Add ${name} to ${playlist.name}?`,
            confirm: "Add",
            url: urls.addUrl,
            fields: [["uri", uri], ["playlist_id", playlist.id]],
        });
        sayChange("");
        closePicker();
        renderPending();
        showPending();
    });

    // --- Dates and times ---

    function clock(ms) {
        const seconds = Math.floor(ms / 1000);
        return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    }

    function ago(date) {
        const minutes = Math.floor((Date.now() - date) / 60000);
        if (minutes < 1) return "just now";
        const [count, unit] =
            minutes < 60 ? [minutes, "minute"] : minutes < 1440 ? [Math.floor(minutes / 60), "hour"] : [Math.floor(minutes / 1440), "day"];
        return `${count} ${unit}${count === 1 ? "" : "s"} ago`;
    }

    const format = (seconds, options) => new Date(seconds * 1000).toLocaleDateString(undefined, options);
    // "2026-08-14" or "2026-08" in words, and nothing for only a year, which is
    // all Spotify has for some older releases.
    function releaseDate(text) {
        const [year, month, day] = (text || "").split("-").map(Number);
        if (!month) return "";
        const options = { day: day ? "numeric" : undefined, month: "long", year: "numeric" };
        return new Date(year, month - 1, day || 1).toLocaleDateString(undefined, options);
    }

    const fullDate = (seconds) => format(seconds, { day: "numeric", month: "long", year: "numeric" });
    // With the year only when it isn't this one.
    const shortDate = (seconds) =>
        new Date(seconds * 1000).getFullYear() === new Date().getFullYear()
            ? format(seconds, { day: "numeric", month: "long" })
            : fullDate(seconds);

    // Phones pause pages in the background, and only the title is kept up to
    // date there anyway, so catch up on coming back.
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) poll();
    });
    setInterval(tick, 1000);
    poll();
})();
