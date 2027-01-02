// The song that's playing, in the header of the menu and every page but the
// homepage. Hidden when nothing is, and a link to the homepage, which has the
// rest about it and the playback buttons.
//
// On the homepage only the menu has one, and now_playing.js says what to show.
// Anywhere else this asks for itself, less often than the homepage does, and
// not at all in the background. It changes the cover's colours behind the page
// with the song too.
const currentSong = (() => {
    const KEY = "rotation:current-song";
    const KEPT_FOR = 60000; // ms one page's song is shown on the next, until it has asked
    const POLL_PLAYING = 30000;
    const POLL_IDLE = 60000; // and after a failure

    const { stateUrl, homeUrl } = document.body.dataset;
    const onHome = document.body.classList.contains("on-home");
    const links = [];
    let shown = null; // {name, title, artists, album, image, paused}, or null
    let pollTimer = null;
    let pollNumber = 0; // so a slow answer can't replace a newer one
    let colouredBy; // the cover last looked at for its colours, or null for none

    // Fills `slot` with the link, for the page's header and the menu's.
    function add(slot) {
        slot.innerHTML = `<a class="current-song" hidden><img alt=""><span><span class="current-song-title"></span><span class="current-song-artists"></span></span></a>`;
        const link = slot.firstElementChild;
        link.href = homeUrl;
        links.push(link);
        fill(link);
        return link;
    }

    function fill(link) {
        link.hidden = !shown;
        if (!shown) return;
        const { name, title, artists, image, paused } = shown;
        const about = `${paused ? "Paused" : "Playing"}: ${name}${artists ? ` by ${artists}` : ""}`;
        link.title = about;
        link.setAttribute("aria-label", about);
        link.classList.toggle("paused", paused);
        link.querySelector(".current-song-title").textContent = title;
        link.querySelector(".current-song-artists").textContent = artists;
        const cover = link.querySelector("img");
        if (!image) cover.removeAttribute("src");
        else if (cover.src !== image) cover.src = image;
    }

    function set(song) {
        shown = song;
        links.forEach(fill);
        document.dispatchEvent(new CustomEvent("current-song", { detail: song })); // for settings.js
        try {
            sessionStorage.setItem(KEY, JSON.stringify({ song, at: Date.now() }));
        } catch {
            // Blocked: the next page shows it once it has asked.
        }
    }

    // `state` is an answer from /api/now-playing.
    function show({ status, track }) {
        const live = (status === "playing" || status === "paused") && track;
        set(live ? { name: track.name, title: track.title, artists: track.artists, album: [track.album, track.year].filter(Boolean).join(", "), image: track.image_url, paused: status === "paused" } : null);
    }

    // The cover's colours, or a plain page for a song without a cover.
    // Light or dark stays as it is while the page is open, and the next page
    // opens in the one for this cover.
    async function showColours(url, number) {
        if (typeof coverBackground === "undefined" || url === colouredBy || coverBackground.isShowing(url)) return;
        const found = url ? await artColours(url) : null;
        if (number !== pollNumber) return;
        colouredBy = url;
        coverBackground.show(url, found);
        if (found && typeof coverTheme !== "undefined") coverTheme.keep(found.theme);
    }

    function schedule(delay) {
        clearTimeout(pollTimer);
        pollTimer = setTimeout(poll, delay);
    }

    async function poll() {
        clearTimeout(pollTimer);
        if (document.hidden) return; // coming back asks again
        const number = ++pollNumber;
        let state;
        try {
            const resp = await fetch(stateUrl);
            if (number !== pollNumber) return;
            if (resp.status === 401) return set(null); // logged out
            if (!resp.ok) throw new Error();
            state = await resp.json();
        } catch {
            // It's only an extra here, so what it last showed stays.
            if (number === pollNumber) schedule(POLL_IDLE);
            return;
        }
        if (number !== pollNumber) return;
        const { status, track, progress_ms } = state;
        let delay = status === "playing" || status === "unknown" ? POLL_PLAYING : POLL_IDLE;
        if (status === "playing" && track.duration_ms) {
            // Look again just after the song should have ended.
            delay = Math.min(delay, Math.max(1000, track.duration_ms - progress_ms + 800));
        }
        schedule(delay);
        show(state);
        if (shown) showColours(shown.image, number);
    }

    try {
        const kept = JSON.parse(sessionStorage.getItem(KEY));
        if (kept && Date.now() - kept.at < KEPT_FOR) shown = kept.song;
    } catch {
        // Blocked or broken: it shows once it has asked.
    }
    document.querySelectorAll(".page-head > .current-song-slot").forEach(add);

    if (!onHome) {
        document.addEventListener("visibilitychange", () => {
            if (!document.hidden) poll();
        });
        // The back button can bring a page back as it was.
        window.addEventListener("pageshow", (e) => {
            if (e.persisted) poll();
        });
        poll();
    }

    return { add, show, get: () => shown };
})();
