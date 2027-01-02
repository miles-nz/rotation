// The Settings page: its tabs, the pictures of what each choice looks like, and
// Save, which floats over the page while there's something to save.
(() => {
    const form = document.getElementById("settings");
    const all = (selector, within = document) => [...within.querySelectorAll(selector)];

    // --- Tabs ---

    // They're all in one form, so Save covers every one.
    const links = all(".tabs a");
    links.forEach((link) =>
        link.addEventListener("click", (e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey) return; // opening it somewhere else
            e.preventDefault();
            const { tab } = link.dataset;
            form.elements.tab.value = tab;
            all("section[data-tab]", form).forEach((section) => (section.hidden = section.dataset.tab !== tab));
            links.forEach((other) => (other === link ? other.setAttribute("aria-current", "page") : other.removeAttribute("aria-current")));
            history.replaceState(null, "", link.href);
        }),
    );

    // --- Save ---

    const bar = document.getElementById("save-bar");
    const buttons = bar.querySelector(".buttons");
    const warning = bar.querySelector(".warning");
    const saved = bar.querySelector(".saved");
    const SCROLL_KEY = "rotation:settings-scroll";
    const values = () => new URLSearchParams([...new FormData(form)].filter(([name]) => name !== "tab")).toString();
    // After a save that didn't work, what's here isn't what's saved.
    const before = warning ? null : values();
    let leaving = false;
    let savedTimer = null;

    function update() {
        const changed = values() !== before;
        if (changed) {
            clearTimeout(savedTimer);
            saved.hidden = true;
            buttons.hidden = false;
        }
        if (changed || saved.hidden) bar.hidden = !changed;
        preview();
        drawScreens();
    }

    const edited = () => {
        if (warning) warning.hidden = true;
        update();
    };
    ["input", "change", "combo-pick"].forEach((type) => form.addEventListener(type, edited));
    // A yearly playlist's row can be added or removed, which is done by now.
    document.getElementById("year-lists").addEventListener("click", () => setTimeout(update));

    form.addEventListener("submit", () => {
        leaving = true;
        try {
            sessionStorage.setItem(SCROLL_KEY, scrollY);
        } catch {} // blocked: it opens at the top
    });
    document.getElementById("discard").addEventListener("click", () => {
        leaving = true;
        location.replace(links.find((link) => link.hasAttribute("aria-current")).href);
    });
    // Asks before leaving with something not saved. This is on the window so that it
    // comes after everything else: a link that only opens the menu is prevented by then.
    const unsaved = () => !leaving && values() !== before;
    const leave = document.getElementById("leave");
    const leaveLink = leave.querySelector("a");
    let sending = null; // the other form that was submitted, as {form, submitter}, if it wasn't a link
    function ask(e, href, other = null, goesBack = false) {
        e.preventDefault();
        leaveLink.href = href;
        leaveLink.toggleAttribute("data-back", goesBack); // see back.js
        sending = other;
        leave.showModal();
    }
    window.addEventListener("click", (e) => {
        const link = e.target.closest("a[href]");
        if (!link || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || link.target === "_blank") return;
        if (!link.closest(".modal")) {
            if (unsaved()) ask(e, link.href, null, link.hasAttribute("data-back"));
            return;
        }
        // It's already been asked, here or by Log out.
        leaving = true;
        if (link !== leaveLink || !sending) return;
        e.preventDefault();
        leave.close();
        sending.form.requestSubmit(sending.submitter);
    });
    window.addEventListener("submit", (e) => {
        if (e.target !== form && !e.defaultPrevented && unsaved()) ask(e, location.href, { form: e.target, submitter: e.submitter });
    });
    // Closing the tab, reloading and the back button: only the browser can ask about those.
    window.addEventListener("beforeunload", (e) => unsaved() && e.preventDefault());
    // The back button can bring the page back as it was.
    window.addEventListener("pageshow", (e) => {
        if (e.persisted) leaving = false;
    });

    if ("saved" in bar.dataset) {
        bar.hidden = false;
        buttons.hidden = true;
        saved.hidden = false;
        saved.textContent = "Saved";
        savedTimer = setTimeout(() => {
            bar.hidden = saved.hidden = true;
            buttons.hidden = false;
        }, 2000);
        // So that reloading doesn't say it again.
        const url = new URL(location);
        url.searchParams.delete("saved");
        history.replaceState(null, "", url);
        try {
            scrollTo(0, Number(sessionStorage.getItem(SCROLL_KEY)));
        } catch {} // as above
    }

    // --- Preview ---

    // The page itself changes to the theme and colours picked, until they're saved or discarded.
    const page = form.dataset; // what's saved
    const darkStyles = all("[data-dark]");
    const scheme = document.querySelector('meta[name="color-scheme"]');
    const opened = { media: darkStyles[0].media, scheme: scheme.content };
    const coloursSwitch = form.elements.cover_background;
    let coloursOn = page.colours === "on";
    let latestTheme = null;

    // Album cover is light, dark or system, by the song that's playing or else the last one.
    async function coverThemeNow() {
        const song = currentSong.get();
        const found = song && song.image ? await artColours(song.image) : null;
        if (found) return found.theme;
        try {
            return localStorage.getItem("rotation:cover-theme"); // see cover_theme.js
        } catch {
            return null; // blocked
        }
    }

    async function previewTheme() {
        const picked = form.elements.theme.value;
        latestTheme = picked;
        let look = opened;
        if (picked !== page.theme) {
            const name = picked === "cover" ? await coverThemeNow() : picked;
            if (latestTheme !== picked) return; // changed since
            const options = all('[name="theme"]', form);
            look = (options.find((option) => option.value === name) || options.find((option) => option.value === "system")).dataset;
        }
        darkStyles.forEach((element) => (element.media = look.media));
        scheme.content = look.scheme;
    }

    function preview() {
        previewTheme();
        if (coloursSwitch.checked !== coloursOn) {
            coloursOn = coloursSwitch.checked;
            // The page's sheet comes and goes with the colours, so keep the switch where it was.
            const top = coloursSwitch.getBoundingClientRect().top;
            coverBackground.turn(coloursOn);
            scrollBy(0, coloursSwitch.getBoundingClientRect().top - top);
        }
    }
    if (!coloursOn) coverBackground.restore(); // ready for when it's turned on
    preview(); // after a save that didn't work, what's picked can already be different

    // --- Pictures ---

    // For both modes, so the page's styles can show whichever it's in.
    const both = (draw) => ["light", "dark"].map((mode) => `<span class="cover-${mode}">${draw(mode)}</span>`).join("");

    // The size to draw a background at. Blocks' blur doesn't shrink with the drawing,
    // so it has to be the picture's own. The rest are drawn as for a whole page.
    const sizeFor = (kind, picture, width, height) => (kind === "blocks" ? [picture.clientWidth, picture.clientHeight] : [width, height]);
    // Calls draw when a picture has a size, which it hasn't on a hidden tab, and when that changes.
    const whenSized = (picture, draw) => new ResizeObserver(() => picture.clientWidth && draw()).observe(picture);

    // Each background, from a cover that really does get it.
    all(".art").forEach(async (picture) => {
        const found = await artColours(picture.querySelector("img").src);
        if (!found) return;
        const back = picture.querySelector(".back");
        const draw = artBackground(found.pixels);
        if (draw) {
            whenSized(picture, () => (back.innerHTML = both((mode) => draw(mode, ...sizeFor(draw.kind[mode], picture, 1280, 800)))));
            return;
        }
        // The glow, as .cover-glow in style.css and dark.css: it fades down the page,
        // except for the corners in dark mode.
        back.innerHTML = both((mode) => {
            const [a, b, c] = found[mode];
            const corners = `radial-gradient(110% 75% at 0% 0%, ${a}, transparent 75%), radial-gradient(100% 70% at 100% 10%, ${b}, transparent 75%)`;
            const middle = `radial-gradient(120% 70% at 50% 75%, ${c}, transparent 80%)`;
            const layer = (background, fades) => `<span class="glow${fades ? " fades" : ""}" style="background: ${background}"></span>`;
            return mode === "light" ? layer(`${corners}, ${middle}`, true) : layer(middle, true) + layer(corners);
        });
    });

    // The full-screen view of the song that's playing, or a made-up one.
    const screens = all(".tv");
    const sample = screens[0].querySelector(".cv").src;
    let song = currentSong.get();
    let drawnFor = null;

    async function drawScreens() {
        const plain = !form.elements.full_screen_facts.checked;
        screens.forEach((screen) => screen.classList.toggle("plain", plain));
        const coloured = form.elements.cover_background.checked;
        const url = song ? song.image : sample;
        const key = JSON.stringify([url, coloured, screens[0].clientWidth]);
        if (key === drawnFor) return;
        drawnFor = key;
        const found = url && coloured ? await artColours(url) : null;
        if (key !== drawnFor) return; // changed since
        const draw = found && artBackground(found.pixels);
        for (const screen of screens) {
            const back = screen.querySelector(".back");
            if (draw) back.innerHTML = draw("dark", ...sizeFor(draw.kind.dark, screen, 1920, 1080));
            else if (url) back.replaceChildren(Object.assign(new Image(), { alt: "", src: url })); // blurred
            else back.replaceChildren();
        }
    }

    function showSong(next) {
        song = next;
        const made = { title: "Song title", artists: "Artist", album: "Album" };
        for (const screen of screens) {
            for (const [name, text] of Object.entries(made)) {
                screen.querySelector(`[data-song="${name}"]`).textContent = song ? song[name] || "" : text;
            }
            const cover = screen.querySelector(".cv");
            const url = song ? song.image : sample;
            cover.style.visibility = url ? "" : "hidden";
            if (url) cover.src = url;
        }
        drawScreens();
    }
    document.addEventListener("current-song", (e) => {
        showSong(e.detail);
        previewTheme();
    });
    whenSized(screens[0], drawScreens);
    showSong(song);
})();
