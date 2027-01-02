// The round back button: goes to the screen before this one, as it was left.
// It isn't the same as the browser's, which goes through every address. This
// skips what isn't worth going back to: another view of the same screen, a
// scan (which would start again), a Done page, and results that have been used.
//
// Without the Navigation API, or a screen to go back to, the button is an
// ordinary link to the page's tool or the homepage (back_url in web/navigation.py).
(() => {
    const CHANGED_KEY = "rotation:changed";
    // `kind` is page, results, done or passing: see page_kind in base.html.
    const { screen, kind } = document.body.dataset;

    // Going back to a page from before something was changed would show it as it was then.
    addEventListener("submit", (e) => {
        if (e.target.method !== "post") return;
        try {
            sessionStorage.setItem(CHANGED_KEY, Date.now());
        } catch {} // blocked: it isn't reloaded
    });

    if (!window.navigation?.currentEntry) return;

    // What each page is, kept with its place in the history. `seen` is when it was loaded.
    const wentBack = performance.getEntriesByType("navigation")[0]?.type === "back_forward";
    const before = navigation.currentEntry.getState();
    const state = { screen, kind, seen: (wentBack && before?.seen) || Date.now() };
    const save = () => navigation.updateCurrentEntry({ state });
    save();
    // Links within the page and history.replaceState() leave it without one.
    navigation.addEventListener("currententrychange", () => {
        if (!navigation.currentEntry.getState()) save();
    });

    function reloadIfChanged() {
        let changed = 0;
        try {
            changed = Number(sessionStorage.getItem(CHANGED_KEY));
        } catch {}
        if (kind === "page" && state.seen < changed) location.reload();
    }
    if (wentBack) reloadIfChanged();
    addEventListener("pageshow", (e) => e.persisted && reloadIfChanged());

    function previous() {
        let used = kind === "done"; // results from before this have been
        for (const entry of navigation.entries().slice(0, navigation.currentEntry.index).reverse()) {
            const page = entry.getState();
            if (page?.kind === "done") used = true;
            if (!page || page.screen === screen) continue;
            if (page.kind === "page" || (page.kind === "results" && !used)) return entry;
        }
        return null;
    }

    // So that opening it in a new tab goes to the same place.
    const button = document.querySelector("#page > .page-head [data-back]");
    const entry = previous();
    if (button && entry) button.href = entry.url;

    // On the window, so that Settings can ask about unsaved changes first.
    addEventListener("click", (e) => {
        if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || !e.target.closest("a[data-back]")) return;
        const entry = previous();
        if (!entry) return;
        e.preventDefault();
        const { committed, finished } = navigation.traverseTo(entry.key);
        for (const done of [committed, finished]) done.catch(() => {}); // stayed on the page
    });
})();
