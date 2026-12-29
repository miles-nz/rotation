// The shine on the logo can follow a phone as it's tilted, as if the
// light stayed still in the room. It's turned on in Settings, for that phone
// only, as each one has to allow it: an iPhone asks, and only after a tap.
const tilt = (() => {
    const KEY = "logo-tilt";
    const STRENGTH = 3; // how far the light moves for a given tilt
    const REACH = 0.9; // the furthest it moves, where 1 would be to the logo's middle
    const SMOOTH = 0.08; // seconds: evens out the sensor's jitter
    const SETTLE = 2.5; // seconds: how soon a new way of holding the phone counts as level

    const possible = window.isSecureContext && "DeviceOrientationEvent" in window && matchMedia("(pointer: coarse)").matches;

    function isOn() {
        try {
            return possible && localStorage.getItem(KEY) === "on";
        } catch {
            return false; // storage is blocked
        }
    }

    // Whether it was saved.
    function save(on) {
        try {
            if (on) localStorage.setItem(KEY, "on");
            else localStorage.removeItem(KEY);
            return true;
        } catch {
            return false;
        }
    }

    // Has to be called from a tap. Resolves to whether the phone allows it.
    async function ask() {
        if (typeof DeviceOrientationEvent.requestPermission !== "function") return true;
        try {
            return (await DeviceOrientationEvent.requestPermission()) === "granted";
        } catch {
            return false;
        }
    }

    // Which way is up, as [right, up] on the screen: [0, 1] when it's upright,
    // [0, 0] when it's flat on a table.
    function upOnScreen({ beta, gamma }) {
        const radians = Math.PI / 180;
        const x = -Math.cos(beta * radians) * Math.sin(gamma * radians);
        const y = Math.sin(beta * radians);
        const turned = ((screen.orientation && screen.orientation.angle) || 0) * radians;
        return [x * Math.cos(turned) - y * Math.sin(turned), x * Math.sin(turned) + y * Math.cos(turned)];
    }

    // Moves the logo's light, by setting --tilt on it: degrees round from where
    // it rests, at the top right. `tapped` is what can ask for permission again,
    // if anything.
    function follow(logo, tapped) {
        if (!isOn() || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
        let level = null; // how the phone's being held, which it slowly gets used to
        let now = null;
        let last = 0;
        let shown = 0;
        let heard = false;

        function moved(event) {
            if (event.beta === null || event.gamma === null) return; // no sensor
            heard = true;
            const up = upOnScreen(event);
            const time = performance.now();
            const passed = (time - last) / 1000;
            last = time;
            if (!level || passed > 1) {
                level = up;
                now = up;
            }
            const towards = (from, to, seconds) => from.map((v, i) => v + (to[i] - v) * (1 - Math.exp(-passed / seconds)));
            now = towards(now, up, SMOOTH);
            level = towards(level, now, SETTLE);
            let [x, y] = now.map((v, i) => (v - level[i]) * STRENGTH);
            const far = Math.hypot(x, y);
            const kept = far && (REACH * Math.tanh(far / REACH)) / far;
            const angle = (Math.atan2(Math.SQRT1_2 + x * kept, Math.SQRT1_2 + y * kept) * 180) / Math.PI - 45;
            if (Math.abs(angle - shown) < 0.2) return;
            shown = angle;
            logo.style.setProperty("--tilt", angle.toFixed(1));
        }

        // Only while the logo can be seen, to save the battery.
        new IntersectionObserver(([{ isIntersecting }]) => {
            if (isIntersecting) addEventListener("deviceorientation", moved);
            else removeEventListener("deviceorientation", moved);
        }).observe(logo);

        // A phone can forget that it was allowed, once the app's been closed.
        // Asking again needs a tap, so it waits for one on the logo.
        if (tapped) tapped.addEventListener("click", () => {
            if (!heard) ask();
        });
    }

    return { possible, isOn, save, ask, follow };
})();
