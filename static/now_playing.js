// The homepage: what's playing on Spotify, and what Rotation knows about it.
//
// Asks what's playing every few seconds while the page is on screen, moving
// the progress bar itself in between. Spotify limits how much an app may ask
// in total, so it asks less often when nothing's playing and not at all in
// the background.
(() => {
    const root = document.getElementById("now-playing");
    const urls = root.dataset;
    const el = (name) => root.querySelector(`[data-np="${name}"]`);

    const POLL_PLAYING = 10000;
    const POLL_IDLE = 30000;
    const POLL_FAILED = 30000;
    const MAX_CHIPS = 6;
    const MAX_DETAIL_RETRIES = 10;
    const PLAY_ICON = "m7 4 13 8-13 8z";
    const PAUSE_ICON = "M8 5v14M16 5v14";

    let state = null; // the last answer from the state url
    let stateAt = 0; // when it arrived, to work out progress since
    let details = null; // about state.track, once they've loaded
    let pollTimer = null;
    let detailsTimer = null;
    let pollNumber = 0; // so a slow answer can't replace a newer one
    let changing = false; // a playback button is waiting on Spotify
    let showAllPlaylists = false;
    let colouredBy = null; // the cover the background's colours came from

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
            throw new Error("Couldn't reach Rotation. Check your connection.");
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
        if (!document.hidden) pollTimer = setTimeout(poll, delay);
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
            show(next);
        } catch (error) {
            if (number !== pollNumber) return;
            say(error.message, true);
            el("message").dataset.from = "poll";
            schedule(POLL_FAILED);
        }
    }

    function show(next) {
        const songBefore = state && state.track && state.track.uri;
        state = next;
        stateAt = Date.now();
        const track = state.track;

        el("empty").hidden = !!track;
        el("song").hidden = !track;
        if (!track) {
            el("empty").textContent =
                state.status === "unknown"
                    ? "Spotify is playing something it doesn't name, like an advert."
                    : "Nothing's playing. Start a song in Spotify and it'll show up here.";
        }
        if (track && track.uri !== songBefore) showTrack(track);
        showColours(track && track.image_url);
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
        }
        showPlayer();
        renderPending();

        const active = state.status === "playing" || state.status === "unknown";
        let delay = active ? POLL_PLAYING : POLL_IDLE;
        if (state.status === "playing" && track.duration_ms) {
            // Look again just after the song should have ended.
            delay = Math.min(delay, Math.max(1000, track.duration_ms - state.progress_ms + 800));
        }
        schedule(delay);
    }

    function showTrack(track) {
        el("name").textContent = track.name;
        el("artists").textContent = track.artists;
        el("album").textContent = track.album || "";
        el("year").textContent = track.year || "";
        const art = el("art");
        art.hidden = !track.image_url;
        if (track.image_url) art.src = track.image_url;
        else art.removeAttribute("src");
    }

    // The cover's colours behind the page, or a plain page without a cover.
    // Turned off in Settings, the page has no .np-glow to colour.
    async function showColours(imageUrl) {
        if (!root.querySelector(".np-glow") || imageUrl === colouredBy) return;
        colouredBy = imageUrl;
        const colours = imageUrl ? await artColours(imageUrl) : null;
        if (colouredBy !== imageUrl) return; // another song has started since
        const [shown, next] = [...root.querySelectorAll(".np-glow")].sort((a) => (a.classList.contains("on") ? -1 : 1));
        if (colours) {
            for (const mode of ["light", "dark"]) {
                colours[mode].forEach((colour, i) => next.style.setProperty(`--${mode}-${i + 1}`, colour));
            }
            // Only dark mode uses this.
            [0, 1].forEach((i) => next.style.setProperty(`--glow-${i + 1}`, colours.glow ? colours.glow[i] : "transparent"));
            next.classList.add("on");
        }
        shown.classList.remove("on");
        document.body.classList.toggle("tinted", !!colours);
    }

    function showPlayer() {
        const track = state.track;
        if (!track) {
            document.title = "Rotation";
            return;
        }
        const live = state.status !== "last";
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
        document.title = playing ? `${track.name} - Rotation` : "Rotation";
        tick();
    }

    function tick() {
        if (!state || !state.track || state.status === "last") return;
        const at = progressNow();
        const length = state.track.duration_ms;
        el("elapsed").textContent = clock(at);
        el("length").textContent = length ? clock(length) : "";
        el("bar").style.width = length ? `${(at / length) * 100}%` : "0";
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

    function renderDetails() {
        el("facts").hidden = false;

        el("plays-row").hidden = !details.plays;
        if (details.plays) {
            const { count, first } = details.plays;
            el("plays").textContent = count
                ? `${count.toLocaleString()}, first heard ${monthYear(first)}`
                : "None yet";
        }

        const listen = details.listen_through;
        el("listen-row").hidden = !listen;
        if (listen) {
            el("listen").textContent = {
                heard: () => `Heard ${dayMonth(listen.at)}`,
                skipped: () => "Skipped",
                unavailable: () => "Can't be played in your country",
                due: () => "Still to come",
                outside: () => "Not in the list",
            }[listen.status]();
        }

        renderPlaylists();
        renderRanking();
    }

    function renderPlaylists() {
        const list = details.playlists;
        const box = el("playlists");
        box.replaceChildren();
        if (list === null) {
            box.append("Shown after the first daily snapshot");
        } else if (!list.length) {
            box.append("No other playlists");
        } else {
            const shown = showAllPlaylists ? list : list.slice(0, MAX_CHIPS);
            shown.forEach((p) => {
                const chip = document.createElement("span");
                chip.className = "np-chip";
                chip.textContent = p.name;
                box.append(chip);
            });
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
        const names = ranking.tiers.filter((t) => ranking.current.includes(t.id)).map((t) => t.name);
        el("ranking-label").textContent = !ranking.ready
            ? "Ranking: reading your playlists…"
            : names.length
              ? `Ranking: in ${names.join(" and ")}`
              : "Ranking: not ranked";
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
    // bottom of the screen.
    function showPending() {
        const card = el("pending").lastElementChild;
        if (card) card.scrollIntoView({ block: "nearest" });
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
    const monthYear = (seconds) => format(seconds, { month: "long", year: "numeric" });
    const dayMonth = (seconds) => format(seconds, { day: "numeric", month: "long" });

    // Phones pause pages in the background, so catch up on coming back.
    document.addEventListener("visibilitychange", () => (document.hidden ? clearTimeout(pollTimer) : poll()));
    setInterval(tick, 1000);
    poll();
})();
