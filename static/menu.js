// Opens the menu and the notifications over the current page instead of
// leaving it, so anything ticked or typed there is still there when they're
// closed. Their links work as ordinary ones if this doesn't run.
(() => {
    const page = document.getElementById("page");
    const tabs = document.querySelectorAll(".tab-bar a");
    const currentTab = document.querySelector('.tab-bar [aria-current="page"]');
    const phone = matchMedia("(max-width: 600px)");
    if (!document.querySelector(".tab-bar")) return;

    let shown = null; // the panel that's open

    function markTab(tab) {
        tabs.forEach((t) => (t === tab ? t.setAttribute("aria-current", "page") : t.removeAttribute("aria-current")));
    }

    // `name` is the panel's id and its links' data-panel. A dropdown hangs
    // from its button on a wide screen; anything else covers the page.
    function setUp(name, title, { dropdown = false, keep = false, onLoad = () => {} } = {}) {
        const element = document.getElementById(name + "-panel");
        const links = document.querySelectorAll(`a[data-panel="${name}"]`);
        const url = links[0].href;
        if (location.pathname === links[0].pathname) return; // already its own page

        const body = document.createElement("div");
        body.className = "menu-body";
        body.innerHTML = `<header class="page-head"><h1>${title}</h1><button type="button" class="menu-button">Close</button></header><div><p class="hint">Loading…</p></div>`;
        body.querySelector("button").addEventListener("click", close);
        element.replaceChildren(body);

        let returnTo = null;
        let loaded = false;

        async function load() {
            try {
                const resp = await fetch(url + "?panel=1");
                // Logged out since: it sends us home, which has the login button.
                if (!resp.ok || resp.redirected) throw new Error();
                body.lastElementChild.innerHTML = await resp.text();
                loaded = true;
                onLoad(body);
            } catch {
                location.href = url;
            }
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
                    element.setAttribute("aria-modal", "true");
                    page.inert = true;
                    document.documentElement.classList.add("menu-open");
                    markTab(document.querySelector(`.tab-bar [data-panel="${name}"]`));
                }
                links.forEach((l) => l.setAttribute("aria-expanded", "true"));
                if (!loaded || !keep) load();
                element.focus();
            },
            close() {
                element.hidden = true;
                element.removeAttribute("aria-modal");
                page.inert = false;
                document.documentElement.classList.remove("menu-open");
                markTab(currentTab);
                links.forEach((l) => l.setAttribute("aria-expanded", "false"));
                returnTo.focus({ preventScroll: true });
            },
            place,
        };

        links.forEach((link) => {
            link.setAttribute("aria-expanded", "false");
            link.addEventListener("click", (e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey) return;
                e.preventDefault();
                shown === panel ? close() : panel.open(link);
            });
        });
    }

    function close() {
        const panel = shown;
        shown = null;
        if (panel) panel.close();
    }

    function showCount(count) {
        document.querySelectorAll("[data-notification-count]").forEach((badge) => {
            badge.textContent = count;
            badge.hidden = !count;
        });
    }

    async function refreshCount() {
        try {
            const resp = await fetch(document.querySelector("[data-count-url]").dataset.countUrl);
            if (resp.ok) showCount((await resp.json()).count);
        } catch {
            // Offline: the next look will do.
        }
    }

    setUp("menu", "Menu", { keep: true });
    setUp("notifications", "Notifications", {
        dropdown: true,
        onLoad: (body) => showCount(Number(body.querySelector("[data-count]").dataset.count)),
    });

    // On the homepage, Now playing just uncovers the page that's already there.
    document.querySelector('[data-tab="home"]').addEventListener("click", (e) => {
        if (currentTab !== e.currentTarget || e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        close();
        currentTab.focus({ preventScroll: true }); // not the tab that was left
        window.scrollTo(0, 0);
    });
    // Closing a panel gives focus back to its tab, which iOS can outline even
    // after a tap. The styles only allow that while a keyboard is being used.
    const usingKeys = (yes) => document.documentElement.classList.toggle("using-keys", yes);
    document.addEventListener("keydown", () => usingKeys(true), true);
    document.addEventListener("pointerdown", () => usingKeys(false), true);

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
