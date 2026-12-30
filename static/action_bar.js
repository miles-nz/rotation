// The buttons under a long list (.action-bar in style.css), which float at the
// bottom of the screen until the page is scrolled down to where they belong.
// Also the choice of playlist above them, on the pages that have one: the
// button says which it is, as it can be pressed from anywhere in the list.
const actionBar = (() => {
    const bar = document.querySelector(".action-bar");
    const form = bar.closest("form");
    const error = document.getElementById("apply-error");
    const existing = document.getElementById("dest-existing");
    const newName = document.getElementById("dest-new-name");
    let picked = "";

    // Just past where the bar settles, so it's off the bottom while it floats.
    const end = document.createElement("div");
    end.className = "action-bar-end";
    bar.after(end);
    new IntersectionObserver((entries) => {
        const entry = entries.at(-1); // the latest, as quick scrolling can bring several
        bar.classList.toggle("floating", !entry.isIntersecting && entry.boundingClientRect.top > 0);
    }).observe(end);

    const toNew = () => form.querySelector('input[name="destination_mode"]:checked').value === "new";

    // ' to "Road Trip"', or nothing until one is chosen.
    function destination() {
        if (!existing) return "";
        const name = toNew() ? newName.value.trim() : picked;
        return name ? ` to "${name}"` : "";
    }

    // Calls update whenever the choice of playlist changes.
    function onDestination(update) {
        form.addEventListener("combo-pick", (e) => {
            picked = e.detail.name;
            update();
        });
        newName.addEventListener("input", update);
        form.querySelectorAll('input[name="destination_mode"]').forEach((radio) => radio.addEventListener("change", update));
    }

    if (error) {
        const clear = () => (error.style.display = "none");
        ["change", "input", "combo-pick"].forEach((type) => form.addEventListener(type, clear));
    }

    // Pressed without a playlist chosen: go to where that's done. On the
    // document, so that it's after the page's own check.
    document.addEventListener("submit", (e) => {
        if (!existing || !e.defaultPrevented || destination()) return;
        if (!form.querySelector('input:is([name="track"], [name="add"]):checked')) return; // nothing to add yet
        const input = toNew() ? newName : existing.querySelector("input");
        const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
        existing.closest("fieldset").scrollIntoView({ block: "center", behavior: still ? "auto" : "smooth" });
        input.focus({ preventScroll: true });
    });

    return { destination, onDestination };
})();
