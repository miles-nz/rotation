// The Album cover theme: light or dark to match the cover on the homepage.
//
// Only the homepage changes while you're looking at it (now_playing.js calls
// show). Every other page opens in the theme for the last cover in this tab, or
// in the last one that had any, and stays that way: current_song.js calls keep
// for the next page. This runs in the head, before the page is drawn, so it's
// never seen in the wrong theme.
const coverTheme = (() => {
    const KEY = "rotation:cover-theme";
    // The media query for the dark styles in each. "system" is for covers that
    // are neither light nor dark, and until there's been a cover.
    const DARK_MEDIA = { light: "not all", dark: "all", system: "(prefers-color-scheme: dark)" };
    const SCHEME = { light: "light", dark: "dark", system: "light dark" };

    let current = null;

    function saved() {
        for (const storage of ["sessionStorage", "localStorage"]) {
            try {
                const theme = window[storage].getItem(KEY);
                if (theme in DARK_MEDIA) return theme;
            } catch {
                // Blocked: the page follows the device until there's a cover.
            }
        }
        return "system";
    }

    function save(theme) {
        for (const storage of ["sessionStorage", "localStorage"]) {
            try {
                window[storage].setItem(KEY, theme);
            } catch {
                // As above.
            }
        }
    }

    function apply(theme) {
        current = theme;
        document.querySelectorAll("[data-dark]").forEach((element) => (element.media = DARK_MEDIA[theme]));
        document.querySelector('meta[name="color-scheme"]').content = SCHEME[theme];
        document.dispatchEvent(new Event("theme-changed")); // for charts, which are drawn in the theme's colours
    }

    const isDark = (theme) => (theme === "system" ? matchMedia(DARK_MEDIA.system).matches : theme === "dark");

    let lastTransition = null;

    // fade: whether the page is on show, so the change should be a gentle one.
    // update: anything else to change on the page with it, such as to the next
    // song. It can return a promise, and so does this, for when both are done.
    // wanted: asked just before the change, as a fade can take a moment to
    // start. If something newer has replaced it by then, nothing changes.
    // While it fades, <html> has the class "theme-fading" (see home.html).
    async function show(theme, fade, update = () => {}, wanted = () => true) {
        const change = () => {
            if (!wanted()) return;
            if (theme !== current) {
                save(theme);
                apply(theme);
            }
            return update();
        };
        const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (!fade || still || !document.startViewTransition || isDark(theme) === isDark(current)) return change();
        const { classList } = document.documentElement;
        classList.add("theme-fading");
        const transition = document.startViewTransition(change);
        lastTransition = transition;
        transition.ready.catch(() => {}); // skipped, so it changed at once instead
        const done = () => lastTransition === transition && classList.remove("theme-fading");
        transition.finished.then(done, done);
        return transition.updateCallbackDone;
    }

    apply(saved());
    // Kept for this tab, so that one open elsewhere can't change it.
    try {
        sessionStorage.setItem(KEY, current);
    } catch {
        // As above.
    }

    // The back button can bring a page back as it was before the homepage changed.
    window.addEventListener("pageshow", (e) => {
        if (e.persisted && saved() !== current) apply(saved());
    });

    return { show, keep: save };
})();
