// Opens the menu and the notifications over the current page instead of
// leaving it, so anything ticked or typed there is still there when they're
// closed. Their links work as ordinary ones if this doesn't run.
(() => {
    const page = document.getElementById("page");
    const phone = matchMedia("(max-width: 600px)");

    let shown = null; // the panel that's open

    // `name` is the panel's id and its links' data-panel. A dropdown hangs
    // from its button on a wide screen; anything else covers the page.
    // `hideTitle` leaves the title for screen readers only.
    function setUp(name, title, { dropdown = false, keep = false, hideTitle = false, onLoad = () => {} } = {}) {
        const element = document.getElementById(name + "-panel");
        const links = document.querySelectorAll(`a[data-panel="${name}"]`);
        if (!links.length) return; // already its own page
        const url = links[0].href;

        const body = document.createElement("div");
        body.className = "menu-body loading";
        body.innerHTML = `<header class="page-head"><a class="logo-link" href="${document.body.dataset.homeUrl}" title="Home" aria-label="rotation home"><span class="logo" aria-hidden="true"></span></a><h1${hideTitle ? ' class="visually-hidden"' : ""}>${title}</h1>${name === "menu" ? '<div class="current-song-slot"></div>' : ""}<button type="button" class="menu-button close-panel"><span>Close</span><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M6 6l12 12" /><path d="M18 6 6 18" /></svg></button></header><div><p class="hint">Loading…</p></div>`;
        body.querySelector("button").addEventListener("click", close);
        element.replaceChildren(body);
        const logo = body.querySelector(".logo-link");
        setUpLogo(logo);
        const slot = body.querySelector(".current-song-slot");
        for (const link of slot ? [logo, currentSong.add(slot)] : [logo]) {
            link.addEventListener("click", (e) => {
                // Already home, under this panel.
                if (!document.body.classList.contains("on-home") || e.metaKey || e.ctrlKey || e.shiftKey) return;
                e.preventDefault();
                close();
            });
        }

        let returnTo = null;
        let loaded = false;
        let loading = null; // so a click while it's loading doesn't start again

        async function fetchContents() {
            const resp = await fetch(url + "?panel=1");
            // Logged out since: it sends us home, which has the login button.
            if (!resp.ok || resp.redirected) throw new Error();
            body.lastElementChild.innerHTML = await resp.text();
            loaded = true;
            body.classList.remove("loading");
            body.lastElementChild.animate({ opacity: [0, 1] }, 150);
            onLoad(body);
        }

        function load() {
            loading ??= fetchContents().finally(() => (loading = null));
            return loading;
        }

        function place() {
            const button = returnTo.getBoundingClientRect();
            element.style.top = `${button.bottom + window.scrollY + 8}px`;
            element.style.right = `${document.documentElement.clientWidth - button.right}px`;
        }

        const panel = {
            element,
            links,
            hangs: false,
            open(link) {
                close();
                shown = panel;
                returnTo = link;
                panel.hangs = dropdown && !phone.matches;
                element.classList.toggle("dropdown", panel.hangs);
                element.removeAttribute("style");
                element.hidden = false;
                if (panel.hangs) {
                    place();
                } else {
                    // Not aria-modal, which would hide the floating button that
                    // closes the menu from screen readers. This covers the rest.
                    page.inert = true;
                    document.documentElement.classList.add("menu-open");
                }
                links.forEach((l) => l.setAttribute("aria-expanded", "true"));
                if (!loaded || !keep) load().catch(() => (location.href = url));
                element.focus();
            },
            close() {
                element.style.setProperty("--scrolled", `${element.scrollTop}px`);
                element.hidden = true;
                page.inert = false;
                document.documentElement.classList.remove("menu-open");
                links.forEach((l) => l.setAttribute("aria-expanded", "false"));
                returnTo.focus({ preventScroll: true });
            },
            place,
        };

        links.forEach((link) => {
            link.setAttribute("aria-expanded", "false");
            // A head start on the click. If it fails, the click tries again.
            if (keep) link.addEventListener("pointerenter", () => loaded || load().catch(() => {}));
            link.addEventListener("click", (e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey) return;
                e.preventDefault();
                shown === panel ? close() : panel.open(link);
            });
        });
    }

    async function close() {
        const panel = shown;
        shown = null;
        if (!panel) return;
        panel.close();
        // Whatever waits for this can start once it's out of sight.
        const moving = panel.element.getAnimations({ subtree: true }).filter((a) => a instanceof CSSTransition);
        await Promise.allSettled(moving.map((a) => a.finished));
        if (shown) return; // opened again
        document.dispatchEvent(new Event("panel-closed"));
    }

    function showCount(count) {
        document.querySelectorAll("[data-notification-count]").forEach((badge) => {
            badge.textContent = count;
            badge.hidden = !count;
        });
    }

    async function refreshCount() {
        try {
            const resp = await fetch(document.body.dataset.countUrl);
            if (resp.ok) showCount((await resp.json()).count);
        } catch {
            // Offline: the next look will do.
        }
    }

    setUp("menu", "Menu", {
        keep: true,
        hideTitle: true,
        onLoad: (body) => body.querySelector(".close-panel").before(body.querySelector(".menu-settings")),
    });
    setUp("notifications", "Notifications", {
        dropdown: true,
        onLoad: (body) => showCount(Number(body.querySelector("[data-count]").dataset.count)),
    });

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") close();
    });
    document.addEventListener("pointerdown", (e) => {
        if (!shown || !shown.hangs || shown.element.contains(e.target)) return;
        if (![...shown.links].some((link) => link.contains(e.target))) close();
    });
    window.addEventListener("resize", () => {
        if (!shown || !shown.hangs) return;
        phone.matches ? close() : shown.place();
    });
    // Coming back with the browser's back button shouldn't find one still open.
    window.addEventListener("pageshow", (e) => {
        if (!e.persisted) return;
        close();
        refreshCount();
    });
    // The page can be left open for days, and a tool can deal with one in place.
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) refreshCount();
    });
    document.addEventListener("notifications-changed", refreshCount);
})();
