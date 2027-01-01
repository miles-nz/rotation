// Gives a number box − and + buttons. The box still works as it did, by typing
// or with the arrow keys, so the buttons are left out of the tab order.
//
// On the input: min and max limit it, data-step is how much a press changes it
// by (1 if there isn't one), and data-start is where it starts from when empty
// (min if there isn't one).
function addStepper(input) {
    const wrap = document.createElement("span");
    wrap.className = "stepper";
    const makeButton = (text, label) => {
        const button = document.createElement("button");
        button.type = "button";
        button.tabIndex = -1;
        button.textContent = text;
        button.setAttribute("aria-label", label);
        return button;
    };
    const less = makeButton("−", "Less");
    const more = makeButton("+", "More");
    if (input.parentNode) input.replaceWith(wrap);
    wrap.append(less, input, more);

    const limit = (name, otherwise) => (input[name] === "" ? otherwise : Number(input[name]));
    const clamp = (n) => Math.min(limit("max", Infinity), Math.max(limit("min", -Infinity), n));
    function sync() {
        const empty = input.value === "";
        less.disabled = input.disabled || empty || Number(input.value) <= limit("min", -Infinity);
        more.disabled = input.disabled || (!empty && Number(input.value) >= limit("max", Infinity));
    }
    function move(direction, times) {
        const step = Number(input.dataset.step || 1) * times;
        const next = input.value === "" ? Number(input.dataset.start || limit("min", 0)) : Number(input.value) + direction * step;
        input.value = clamp(next);
        input.dispatchEvent(new Event("input", { bubbles: true }));
    }

    const HOLD_MS = 400;
    const REPEAT_MS = 70;
    const FASTER_AFTER = 20; // repeats, then ten at a time
    [[less, -1], [more, 1]].forEach(([button, direction]) => {
        let timer = null;
        const stop = () => {
            if (timer === null) return;
            clearTimeout(timer);
            timer = null;
            input.dispatchEvent(new Event("change", { bubbles: true }));
        };
        const repeat = (count) => {
            move(direction, count > FASTER_AFTER ? 10 : 1);
            if (button.disabled) stop();
            else timer = setTimeout(() => repeat(count + 1), REPEAT_MS);
        };
        button.addEventListener("pointerdown", (e) => {
            if (e.button !== 0 || button.disabled) return;
            timer = setTimeout(() => repeat(1), HOLD_MS);
            move(direction, 1);
            if (button.disabled) stop();
        });
        ["pointerup", "pointerleave", "pointercancel"].forEach((type) => button.addEventListener(type, stop));
        // Pressed by something other than a pointer, such as a screen reader.
        button.addEventListener("click", (e) => {
            if (e.detail) return;
            move(direction, 1);
            input.dispatchEvent(new Event("change", { bubbles: true }));
        });
        button.addEventListener("contextmenu", (e) => e.preventDefault()); // a long press on a phone
    });
    input.addEventListener("input", sync);
    // In case the page has changed it since.
    wrap.addEventListener("pointerenter", sync);
    sync();
    return wrap;
}

// Gives a .choices row its groove when it fits on one line, as one that wraps
// would look like several. Runs again when the row's size or contents change.
function addGroove(row) {
    const GROOVE = 6; // its padding, from side to side
    new ResizeObserver(() => {
        row.classList.remove("one-line"); // so that it's as wide as it can be
        const gap = parseFloat(getComputedStyle(row).columnGap) || 0;
        const needed = [...row.children].reduce((sum, item) => sum + item.getBoundingClientRect().width + gap, GROOVE);
        row.classList.toggle("one-line", row.children.length > 0 && needed <= row.clientWidth);
    }).observe(row);
}

document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".choices").forEach(addGroove);
    document.querySelectorAll('input[type="number"]').forEach((input) => {
        if (!input.closest(".stepper")) addStepper(input);
    });
});
