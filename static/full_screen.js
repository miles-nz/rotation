// The homepage's full-screen view: the song that's playing, for a TV or other
// large screen. now_playing.js tells it what's playing and what's known about
// the song, so it asks Spotify for nothing itself.
//
//   fullScreen.setSong(track, emptyText)  what's playing, or null
//   fullScreen.setDetails(details)        about that song, or null until they've loaded
//   fullScreen.setProgress(elapsed, length, part)  as shown, with part from 0 to 1, or nothing to hide it
const fullScreen = (() => {
    const HIDE_AFTER = 3000; // ms without the mouse moving
    const FACT_EVERY = 9000; // ms, or longer for a long fact
    const PER_LETTER = 75;

    const view = document.getElementById("full-screen");
    const opener = document.getElementById("full-screen-open");
    const page = document.getElementById("page");
    const el = (name) => view.querySelector(`[data-fs="${name}"]`);
    const wantsFacts = view.dataset.facts === "true";
    const edge = view.classList.contains("edge");

    let track = null;
    let items = []; // the stats and facts, in the order they're shown
    let at = 0;
    let factTimer = null;
    let hideTimer = null;
    let wakeLock = null;
    let mouseAt = null;

    // --- Text ---

    // Sizes to try, as [size, lines], until one holds all of the text. Past the
    // last it's cut short with an ellipsis.
    function fit(text, sizes) {
        for (const [size, lines] of sizes) {
            text.style.setProperty("--size", size);
            text.style.webkitLineClamp = lines;
            if (text.scrollHeight <= text.clientHeight + 1) return;
        }
    }

    function fitText() {
        if (view.hidden || !track) return;
        const bigger = view.classList.contains("plain") && !edge;
        fit(el("title"), edge ? [[92, 3], [76, 3], [62, 4]] : [...(bigger ? [[120, 3]] : []), [104, 3], [86, 3], [68, 4]]);
        fit(el("artists"), edge ? [[46, 2], [38, 2]] : [[52, 2], [42, 2]]);
        fit(el("album"), edge ? [[32, 2], [28, 2]] : [[34, 2], [28, 2]]);
        fitItem();
    }

    // A fact shrinks until it fits its box.
    function fitItem() {
        const box = el("item");
        const text = box.querySelector("p:last-child");
        if (!text) return;
        const sizes = box.querySelector(".fs-big") ? [34, 28] : edge ? [40, 34, 29, 25] : [38, 32, 28, 24];
        for (const size of sizes) {
            text.style.setProperty("--size", size);
            if (box.firstElementChild.offsetHeight <= box.clientHeight) return;
        }
    }

    // --- Background ---

    const colourOf = (r, g, b) => Math.max(r, g, b) - Math.min(r, g, b);

    function pixels(image, size) {
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = size;
        const context = canvas.getContext("2d");
        context.imageSmoothingQuality = "high";
        context.drawImage(image, 0, 0, size, size);
        const { data } = context.getImageData(0, 0, size, size);
        return Array.from({ length: size * size }, (_, i) => data.subarray(i * 4, i * 4 + 3));
    }

    // How much to dim a blurred cover, so white text can be read on its
    // brightest part. Vivid colours are lost in the blur when there's only a
    // little of them, so those are strengthened. A dull cover is left about as
    // it is: its faint tints would turn into colours that aren't on it.
    function blurFor(image) {
        const LEAST = 1.25;
        let dim = 0.3;
        let richer = LEAST;
        try {
            const blurred = pixels(image, 8);
            const brightest = Math.max(1, ...blurred.map(([r, g, b]) => 0.2126 * r + 0.7152 * g + 0.0722 * b));
            const left = blurred.reduce((sum, pixel) => sum + colourOf(...pixel), 0) / blurred.length;
            // The most colourful twentieth of the cover, from 0 (dull) to 1.
            const colours = pixels(image, 32).map((pixel) => colourOf(...pixel)).sort((a, b) => b - a);
            const vivid = Math.min(1, Math.max(0, (colours[Math.floor(colours.length / 20)] - 50) / 40));
            dim = Math.min(0.9, (0.33 * 255) / brightest);
            richer = LEAST + vivid * (Math.min(3.2, Math.max(LEAST, 50 / Math.max(1, left))) - LEAST);
        } catch {} // a browser that won't let covers be read
        return `blur(calc(120 * var(--u))) saturate(${richer.toFixed(2)}) brightness(${dim.toFixed(3)})`;
    }

    // The homepage's drawing for the cover (see art_background.js), or null for
    // the blurred cover: if it would have the glow, or Album art colours is off.
    async function drawingFor(url) {
        if (typeof artBackground === "undefined") return null;
        const found = await artColours(url);
        const draw = found && artBackground(found.pixels);
        return draw && draw.kind.dark !== "glow" ? draw : null;
    }

    function load(url) {
        return new Promise((resolve) => {
            const image = new Image();
            image.crossOrigin = "anonymous";
            image.alt = "";
            image.onload = () => resolve(image);
            image.onerror = () => resolve(null);
            image.src = url;
        });
    }

    let backgroundUrl = null;
    let drawing = null; // the current background's, if it has one
    const follow = typeof followMouse === "undefined" ? () => {} : followMouse(view);
    async function showBackground(url) {
        if (url === backgroundUrl) return;
        backgroundUrl = url;
        const draw = url ? await drawingFor(url) : null;
        const image = url && !draw ? await load(url) : null;
        if (url !== backgroundUrl) return; // another song has started since
        const [shown, next] = [...el("back").children].sort((a) => (a.classList.contains("on") ? -1 : 1));
        shown.classList.remove("on");
        drawing = draw;
        if (image) {
            image.style.filter = blurFor(image);
            const drift = document.createElement("div");
            drift.className = "fs-drift";
            drift.append(image);
            next.replaceChildren(drift);
        } else next.replaceChildren();
        if (draw || image) next.classList.add("on");
        fitDrawing();
        // Once it's faded out there's no need to keep moving it.
        setTimeout(() => shown.classList.contains("on") || shown.replaceChildren(), 1500);
    }

    // Drawn to fit the screen. While its size is changing, as when the window grows
    // to fill it, the drawing's only stretched, then drawn again once that's done.
    let drawnSize = null;
    let redrawTimer = null;
    function fitDrawing() {
        clearTimeout(redrawTimer);
        if (view.hidden || !drawing) return follow(null);
        const back = el("back");
        const layer = back.querySelector(".on");
        const [width, height] = [back.offsetWidth, back.offsetHeight];
        const shown = layer.firstElementChild;
        if (!shown) redraw(layer, width, height);
        else {
            const same = width === drawnSize[0] && height === drawnSize[1];
            shown.style.transform = same ? "" : `scale(${width / drawnSize[0]}, ${height / drawnSize[1]})`;
            if (!same) redrawTimer = setTimeout(() => view.hidden || redraw(layer, width, height), 250);
        }
        follow(layer); // again even if it's the same, as its animations restart when it's hidden
    }

    function redraw(layer, width, height) {
        const animations = () => (layer.getAnimations ? layer.getAnimations({ subtree: true }) : []);
        const times = animations().map((animation) => animation.currentTime);
        layer.replaceChildren(drawing.moving(width, height));
        drawnSize = [width, height];
        // Carries on from where it was.
        const now = animations();
        if (now.length === times.length) now.forEach((animation, i) => (animation.currentTime = times[i]));
        follow(layer);
    }

    // --- Stats and facts ---

    const nth = (n) => {
        const ending = n % 100 >= 11 && n % 100 <= 13 ? "th" : { 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th";
        return n.toLocaleString() + ending;
    };
    const most = (rank, what) => (rank === 1 ? `your most played ${what}` : `your ${nth(rank)} most played ${what}`);
    const stat = (big, rest) => ({ big, rest, text: `${big} ${rest}` });

    function statsFor({ plays, artist, year_ranks: yearRanks }) {
        const inYears = yearRanks.map(({ year, position, total }) =>
            stat(`#${position.toLocaleString()}`, `in your ${year} list, out of ${total.toLocaleString()} ${total === 1 ? "song" : "songs"}`),
        );
        if (!plays) return inYears;
        const all = plays.periods.all;
        const stats = [...inYears];
        if (all.count) stats.push(stat(all.count.toLocaleString(), `${all.count === 1 ? "play" : "plays"}, ${most(all.rank, "song")}`));
        if (plays.first) {
            const date = new Date(plays.first * 1000);
            const day = date.toLocaleDateString(undefined, { day: "numeric", month: "long" });
            stats.push({
                big: String(date.getFullYear()),
                rest: `is when you first played this, on ${day}`,
                text: `You first played this on ${date.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })}`,
            });
        }
        if (all.artist_count) {
            stats.push(stat(all.artist_count.toLocaleString(), `${all.artist_count === 1 ? "play" : "plays"} of ${artist}, ${most(all.artist_rank, "artist")}`));
        }
        return stats;
    }

    // Takes turns, starting with a fact. Whichever there's more of has the rest.
    function mix(facts, stats) {
        const mixed = [];
        for (let i = 0; i < Math.max(facts.length, stats.length); i++) {
            if (i < facts.length) mixed.push({ text: facts[i] });
            if (i < stats.length) mixed.push(stats[i]);
        }
        return mixed;
    }

    function showItem(index) {
        clearTimeout(factTimer);
        at = index;
        const item = items[at];
        const content = document.createElement("div");
        for (const [text, className] of edge && item.big ? [[item.big, "fs-big"], [item.rest, ""]] : [[item.text, ""]]) {
            const line = document.createElement("p");
            line.className = className;
            line.textContent = text;
            content.append(line);
        }
        el("item").replaceChildren(content);
        [...el("dots").children].forEach((dot, i) => (i === at ? dot.setAttribute("aria-current", "true") : dot.removeAttribute("aria-current")));
        fitItem();
        keepTurning();
    }

    function keepTurning() {
        clearTimeout(factTimer);
        if (view.hidden || items.length < 2) return;
        factTimer = setTimeout(() => showItem((at + 1) % items.length), Math.max(FACT_EVERY, items[at].text.length * PER_LETTER));
    }

    function showItems(next) {
        // Details are asked for again while plays are being updated.
        const showing = items[at] && items[at].text;
        if (JSON.stringify(next) === JSON.stringify(items)) return;
        items = next;
        el("dots").replaceChildren(
            ...(items.length > 1 ? items : []).map((_, i) => {
                const dot = document.createElement("button");
                dot.type = "button";
                dot.setAttribute("aria-label", `${i + 1} of ${items.length}`);
                dot.append(document.createElement("span"));
                dot.addEventListener("click", () => showItem(i));
                return dot;
            }),
        );
        if (items.length) showItem(Math.max(0, items.findIndex((item) => item.text === showing)));
        else {
            clearTimeout(factTimer);
            el("item").replaceChildren();
        }
    }

    function setPlain(plain) {
        view.classList.toggle("plain", plain);
        el("facts").hidden = plain;
    }

    // --- What now_playing.js calls ---

    function setSong(next, emptyText) {
        const changed = (next && next.uri) !== (track && track.uri);
        track = next;
        view.classList.toggle("nothing", !track);
        el("empty").hidden = !!track;
        el("empty").textContent = track ? "" : emptyText;
        if (!changed) return;
        showItems([]);
        showBackground(track && track.image_url);
        if (!track) return;
        // Only songs have any. Until this one's have loaded, their place is
        // kept if the last song had some, so the page doesn't jump.
        if (!wantsFacts || track.kind !== "song") setPlain(true);
        el("title").textContent = track.title;
        el("artists").textContent = track.artists;
        el("album").textContent = [track.album, track.year].filter(Boolean).join(", ");
        const cover = el("cover");
        cover.hidden = !track.image_url;
        if (track.image_url) cover.src = track.image_url;
        else cover.removeAttribute("src");
        fitText();
    }

    function setDetails(details) {
        if (!wantsFacts || !details || !track || details.uri !== track.uri) return;
        const next = mix(details.facts, statsFor(details));
        const wasPlain = view.classList.contains("plain");
        setPlain(!next.length);
        showItems(next);
        if (wasPlain !== !next.length) fitText();
    }

    function setProgress(elapsed, length, part) {
        el("player").hidden = part === undefined;
        if (part === undefined) return;
        el("elapsed").textContent = elapsed;
        el("length").textContent = length;
        el("bar").style.width = `${part * 100}%`;
    }

    // --- Opening and closing ---

    // The close button and pointer show while the mouse is moving.
    function wake() {
        view.classList.remove("still");
        clearTimeout(hideTimer);
        hideTimer = setTimeout(() => view.classList.add("still"), HIDE_AFTER);
    }

    // Keeps the screen on. The browser stops doing that when the page is hidden.
    async function stayAwake() {
        if (view.hidden || document.hidden || !navigator.wakeLock) return;
        try {
            const lock = await navigator.wakeLock.request("screen");
            if (view.hidden) lock.release();
            else wakeLock = lock;
        } catch {} // such as on low battery
    }

    function open() {
        view.hidden = false;
        page.inert = true;
        document.documentElement.classList.add("fs-open");
        view.focus();
        // Without it, as on an iPhone, the view still fills the window.
        const request = view.requestFullscreen || view.webkitRequestFullscreen;
        if (request) Promise.resolve(request.call(view)).then(() => view.hidden && leaveFullscreen()).catch(() => {});
        fitText();
        keepTurning();
        wake();
        stayAwake();
    }

    const fullscreenElement = () => document.fullscreenElement || document.webkitFullscreenElement;
    const leaveFullscreen = () => {
        if (fullscreenElement()) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    };

    function close() {
        if (view.hidden) return;
        view.hidden = true;
        page.inert = false;
        document.documentElement.classList.remove("fs-open");
        clearTimeout(factTimer);
        clearTimeout(hideTimer);
        if (wakeLock) wakeLock.release();
        wakeLock = null;
        leaveFullscreen();
        opener.focus();
    }

    opener.addEventListener("click", open);
    el("close").addEventListener("click", close);
    view.addEventListener("pointermove", (e) => {
        // Browsers also say it moved when what's under it changes.
        const now = `${e.screenX},${e.screenY}`;
        if (now !== mouseAt) wake();
        mouseAt = now;
    });
    view.addEventListener("pointerdown", wake);
    document.addEventListener("keydown", (e) => {
        if (view.hidden) return;
        wake();
        if (e.key === "Escape") close();
    });
    // Leaving full screen any other way, such as with Esc, closes it too.
    for (const name of ["fullscreenchange", "webkitfullscreenchange"]) {
        document.addEventListener(name, () => fullscreenElement() || close());
    }
    document.addEventListener("visibilitychange", stayAwake);
    new ResizeObserver(() => {
        fitText();
        fitDrawing();
    }).observe(view);
    document.fonts.ready.then(fitText);

    return { setSong, setDetails, setProgress };
})();
