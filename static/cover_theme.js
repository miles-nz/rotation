// The Album cover theme: light or dark to match the cover on the homepage.
//
// Only the homepage changes while you're looking at it (now_playing.js calls
// show). Every other page opens the way the homepage last looked in this tab,
// or in the last one that had it open, and stays that way. This runs in the
// head, before the page is drawn, so it's never seen in the wrong theme.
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

    // fade: whether the page is on show, so the change should be a gentle one.
    function show(theme, fade) {
        if (theme === current) return;
        save(theme);
        const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (!fade || still || !document.startViewTransition || isDark(theme) === isDark(current)) {
            apply(theme);
            return;
        }
        const change = document.startViewTransition(() => apply(theme));
        change.ready.catch(() => {}); // skipped, so it changed at once instead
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

    return { show };
})();
