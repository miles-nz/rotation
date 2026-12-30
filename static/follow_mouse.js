// Makes the full-screen view's moving background (see art_background.js) react
// a little to the mouse, then settle once it stops:
//   - everything moves faster while the mouse does
//   - [data-lean="x y sweep"] leans towards the mouse by up to x and y units, or
//     away if they're negative, and is swept along by its sideways movement
//   - [data-roll="amount"] is a wave, which is pushed along by that movement
//
//   const follow = followMouse(view)
//   follow(element)  the background to move from now on, or null
function followMouse(view) {
    const FASTEST = 1.6; // times the usual speed
    const HARDEST = 255; // units a push can sweep things by
    const ROLL = 0.0004; // of a wave's length a second, for each unit of push
    const REST_AFTER = 3000; // ms without the mouse moving

    const still = matchMedia("(prefers-reduced-motion: reduce)");
    let background = null;
    let leans = [];
    let rolls = [];
    let towards = [0, 0]; // where the mouse is, from -1 to 1
    let lean = [0, 0]; // the same, but catching up slowly
    let hurry = 0; // from 0 to 1
    let push = 0; // to the right, or left if it's negative
    let speed = 1;
    let last = null; // the mouse's last {x, y, time}
    let before = 0; // the last frame's time
    let frame = 0;

    const within = (most, v) => Math.max(-most, Math.min(most, v));
    const catchUp = (seconds, slowness) => 1 - Math.exp(-seconds / slowness);

    function setSpeed(next) {
        speed = next;
        for (const animation of background.getAnimations({ subtree: true })) animation.playbackRate = speed;
    }

    function step(now) {
        const seconds = Math.min(0.05, Math.max(0, now - before) / 1000);
        before = now;
        if (now - last.time > REST_AFTER || still.matches) towards = [0, 0];
        lean = lean.map((v, i) => v + (towards[i] - v) * catchUp(seconds, 1.2));
        hurry -= hurry * catchUp(seconds, 1.1);
        push -= push * catchUp(seconds, 1.3);

        const settled = !towards[0] && !towards[1] && Math.hypot(...lean) < 0.002 && hurry < 0.02 && Math.abs(push) < 1;
        if (settled) [lean, hurry, push] = [[0, 0], 0, 0];
        if (background) {
            for (const [layer, x, y, sweep] of leans) {
                const across = lean[0] * x + push * sweep;
                layer.style.translate = `calc(${across.toFixed(2)} * var(--unit)) calc(${(lean[1] * y).toFixed(2)} * var(--unit))`;
            }
            for (const { animation, length, by } of rolls) {
                const at = animation.currentTime + push * by * ROLL * seconds * length;
                // Before its start it wouldn't be moving at all.
                if (push) animation.currentTime = at < 0 ? at + length : at;
            }
            const next = 1 + (FASTEST - 1) * hurry;
            if (Math.abs(next - speed) > 0.02 || (settled && speed !== 1)) setSpeed(next);
        }
        frame = settled ? 0 : requestAnimationFrame(step);
    }

    view.addEventListener("pointermove", (e) => {
        if (e.pointerType !== "mouse" || still.matches) return;
        const box = view.getBoundingClientRect();
        const x = (e.clientX - box.left) / box.width;
        const y = (e.clientY - box.top) / box.height;
        // Browsers also say it moved when what's under it changes.
        if (last && x === last.x && y === last.y) return;
        const time = performance.now();
        if (last && time - last.time < 200) {
            hurry = Math.min(1, hurry + Math.hypot(x - last.x, y - last.y) * 0.8);
            push = within(HARDEST, push + (x - last.x) * 525);
        }
        last = { x, y, time };
        towards = [within(1, x * 2 - 1), within(1, y * 2 - 1)];
        if (frame) return;
        before = time;
        frame = requestAnimationFrame(step);
    });

    return (element) => {
        // Without getAnimations, as in an old TV's browser, it ignores the mouse.
        background = element && element.getAnimations ? element : null;
        speed = 1;
        leans = background ? [...background.querySelectorAll("[data-lean]")].map((layer) => [layer, ...layer.dataset.lean.split(" ").map(Number)]) : [];
        rolls = [];
        for (const layer of background ? background.querySelectorAll("[data-roll]") : []) {
            const [animation] = layer.getAnimations(); // none if motion is reduced
            if (animation) rolls.push({ animation, length: animation.effect.getTiming().duration, by: Number(layer.dataset.roll) });
        }
    };
}
