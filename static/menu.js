// Opens the menu over the current page instead of leaving it, so anything
// ticked or typed there is still there when it's closed. The links work as
// ordinary ones to /menu if this doesn't run.
(() => {
    const panel = document.getElementById("menu-panel");
    const page = document.getElementById("page");
    const tabs = document.querySelectorAll(".tab-bar a");
    const openers = document.querySelectorAll("a[data-menu]");
    const currentTab = document.querySelector('.tab-bar [aria-current="page"]');
    if (!panel || location.pathname === openers[0].pathname) return;

    let returnTo = null;
    let loaded = false;

    function markTab(tab) {
        tabs.forEach((t) => (t === tab ? t.setAttribute("aria-current", "page") : t.removeAttribute("aria-current")));
    }

    async function load(url) {
        const body = document.createElement("div");
        body.className = "menu-body";
        body.innerHTML =
            '<header class="page-head"><h1>Menu</h1><button type="button" class="menu-button">Close</button></header><div><p class="hint">Loading…</p></div>';
        body.querySelector("button").addEventListener("click", close);
        panel.replaceChildren(body);
        try {
            const resp = await fetch(url + "?panel=1");
            // Logged out since: /menu sends us home, which has the login button.
            if (!resp.ok || resp.redirected) throw new Error();
            body.lastElementChild.innerHTML = await resp.text();
            loaded = true;
        } catch {
            location.href = url;
        }
    }

    function open(link) {
        returnTo = link;
        panel.hidden = false;
        page.inert = true;
        document.documentElement.classList.add("menu-open");
        markTab(document.querySelector('[data-tab="menu"]'));
        if (!loaded) load(link.href);
        panel.focus();
    }

    function close() {
        panel.hidden = true;
        page.inert = false;
        document.documentElement.classList.remove("menu-open");
        markTab(currentTab);
        if (returnTo) returnTo.focus();
    }

    openers.forEach((link) =>
        link.addEventListener("click", (e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey) return;
            e.preventDefault();
            panel.hidden ? open(link) : close();
        })
    );
    // On the homepage, Now playing just uncovers the page that's already there.
    document.querySelector('[data-tab="home"]').addEventListener("click", (e) => {
        if (currentTab !== e.currentTarget || e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        if (!panel.hidden) close();
        window.scrollTo(0, 0);
    });
    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && !panel.hidden) close();
    });
    // Coming back with the browser's back button shouldn't find it still open.
    window.addEventListener("pageshow", (e) => {
        if (e.persisted && !panel.hidden) close();
    });
})();
