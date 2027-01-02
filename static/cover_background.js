// The cover's colours behind every page, on selected buttons and in the logo.
//
// They change with the song: now_playing.js calls show on the homepage, and
// current_song.js on every other page. A page opens with the last ones in this
// tab, or in the last one that had any. base.html calls restore before the page
// is drawn, so it's never seen without them.
//
// What's kept is what artColours() found, not the drawing, so that it's drawn to
// fit the window and by what's turned on in Settings now.
const coverBackground = (() => {
    const KEY = "rotation:cover-background";

    let shownUrl = null; // the cover it's showing, or null for a plain page
    let drawShape = null; // draws that cover's background, if it isn't the glow

    // What it's drawn in, from base.html. On the Settings page it can be off the
    // page, or not there to begin with: see turn.
    let layers = null;
    function behind() {
        layers ||= document.querySelector(".cover-background");
        if (!layers) {
            layers = Object.assign(document.createElement("div"), { className: "cover-background", innerHTML: '<div class="cover-glow"></div>'.repeat(2) });
            layers.setAttribute("aria-hidden", "true");
        }
        return layers;
    }
    const tint = () => document.body.classList.toggle("tinted", behind().isConnected && !!behind().querySelector(".on"));

    // {url, found}, or null if there's nothing kept or it can't be read.
    function saved() {
        for (const storage of ["sessionStorage", "localStorage"]) {
            try {
                const kept = JSON.parse(window[storage].getItem(KEY));
                if (!kept) continue;
                if (kept.found) kept.found.pixels = Uint8ClampedArray.from(atob(kept.found.pixels), (c) => c.charCodeAt(0));
                return kept;
            } catch {
                // Blocked or broken: the page is plain until there's been a cover.
            }
        }
        return null;
    }

    function save(url, found, storages) {
        const kept = JSON.stringify({ url, found: found && { ...found, pixels: btoa(String.fromCharCode(...found.pixels)) } });
        for (const storage of storages) {
            try {
                window[storage].setItem(KEY, kept);
            } catch {
                // As above.
            }
        }
    }

    // The colours are set on the body because the menu and notifications use them too.
    function paint(url, found) {
        if ((found ? url : null) === shownUrl) return;
        shownUrl = found ? url : null;
        const colours = found && found.light ? found : null; // not every cover has enough for the glow
        const shape = found && artBackground(found.pixels); // instead of the glow
        const [shown, next] = [...behind().children].sort((a) => (a.classList.contains("on") ? -1 : 1));
        if (colours) {
            for (const mode of ["light", "dark"]) {
                colours[mode].forEach((colour, i) => next.style.setProperty(`--${mode}-${i + 1}`, colour));
            }
            // Only dark mode uses this.
            [0, 1].forEach((i) => next.style.setProperty(`--glow-${i + 1}`, colours.glow ? colours.glow[i] : "transparent"));
        }
        drawShape = shape;
        for (const mode of ["light", "dark"]) next.classList.toggle(`shaped-${mode}`, !!shape);
        next.replaceChildren();
        if (colours || shape) next.classList.add("on");
        shown.classList.remove("on");
        const { button = {} } = colours || {};
        const dot = (found && found.dot) || {};
        const onDot = (found && found.onDot) || {};
        // The menu's sheet, in two different colours if the cover has them. The last dark one is its main colour.
        const { light = [], dark = [] } = colours || {};
        const onBody = {
            "--pick-light": button.light,
            "--pick-dark": button.dark,
            "--dot-light": dot.light,
            "--dot-dark": dot.dark,
            "--on-dot-light": onDot.light,
            "--on-dot-dark": onDot.dark,
            "--sheet-light-1": light[0],
            "--sheet-light-2": light[2] === light[0] ? light[1] : light[2],
            "--sheet-dark": dark[2],
        };
        for (const [name, colour] of Object.entries(onBody)) {
            if (colour) document.body.style.setProperty(name, colour);
            else document.body.style.removeProperty(name);
        }
        tint();
        // Last, as asking for the window's size can start the fades above, which
        // a page that's opening shouldn't have.
        fillShape();
    }

    // Drawn for both modes, so the page's styles can show whichever it's in.
    function fillShape() {
        if (!drawShape) return;
        behind().querySelector(".on").innerHTML = ["light", "dark"]
            .map((mode) => `<div class="cover-${mode}">${drawShape(mode, innerWidth, innerHeight)}</div>`)
            .join("");
    }

    // They stretch with the window, then are drawn again to fit it.
    let resizeTimer = null;
    window.addEventListener("resize", () => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(fillShape, 200);
    });

    function restore() {
        const kept = saved();
        if (!kept) return;
        paint(kept.url, kept.found);
        // Kept for this tab, so that one open elsewhere can't change it.
        save(kept.url, kept.found, ["sessionStorage"]);
    }

    // The back button can bring a page back as it was before the homepage changed.
    window.addEventListener("pageshow", (e) => {
        if (e.persisted) restore();
    });

    return {
        restore,
        isShowing: (url) => url === shownUrl,
        // Shows or hides it all, for the preview in Settings. It keeps up with the song either way.
        turn(on) {
            if (on) document.body.prepend(behind());
            else behind().remove();
            tint();
        },
        // found: from artColours(url), or null for a plain page.
        show(url, found) {
            paint(url, found);
            save(url, found, ["sessionStorage", "localStorage"]);
        },
    };
})();
