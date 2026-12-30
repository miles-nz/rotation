// Picks one of four backgrounds for every page and the full-screen view to suit
// a cover, and draws it.
//
// Most covers' is the glow, the plain gradient in style.css. The others are:
//   waves   the cover's colours from top to bottom, as curved bands
//   blocks  its main colours, as large blurred shapes
//   glass   the cover itself in large squares, as if through ribbed glass
//
// artBackground(pixels), given the ones from artColours(), is null for the glow,
// or draw(mode, width, height), which returns an <svg> to fill the page with.
// draw.kind is which one it is in {light, dark}. If one of those is "glow", which
// takes a background being turned off, its drawing is empty.
// draw.moving(width, height) is the dark one for the full-screen view, an element: its
// parts each move on their own, by full_screen.css and follow_mouse.js.
// Every colour is kept pale enough (light mode) or dark enough (dark mode) for
// the text colours under .tinted in style.css to be read on it.
const artBackground = (() => {
    const { toLab, fromLab } = artColours;
    // Turned off in Settings, so the glow is used where they'd have been.
    const off = (document.currentScript.dataset.off || "").split(" ");
    const SIZE = 32; // pixels a side
    const COUNT = SIZE * SIZE;

    // What suits what was judged by eye, on 17 covers. Distances are in OKLab.
    const PLAIN_EDGE = 0.65; // of the border in one colour, for a plain background
    const SUBJECT = 0.15; // of the cover that's something else, in front of it
    const COLOUR_CHANGE = 0.04; // in saturation, or the glass has nothing to show
    const HALVES_DIFFER = 0.12; // the top half from the bottom
    const FEW_HUES = 2;
    const MANY_HUES = 4;
    const FLAT = 0.6; // of the cover in just three colours
    const FLAT_SUBJECT = 0.1; // like SUBJECT, so it's not all one colour
    const DARK_COVER = 0.45; // average lightness: glass from these is dull on a light page

    const BANDS = [3, 6]; // the fewest and most waves
    const SAME_BAND = 0.012; // how little two of them can differ by

    const chroma = ([, x, y]) => Math.hypot(x, y);
    const hue = ([, x, y]) => (Math.atan2(y, x) * 180) / Math.PI;
    const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
    const average = (labs) => [0, 1, 2].map((i) => labs.reduce((sum, lab) => sum + lab[i], 0) / labs.length);
    const times = (n, make) => Array.from({ length: n }, (_, i) => make(i));
    const css = (rgb) => `rgb(${rgb.map((v) => Math.round(Math.min(1, Math.max(0, v)) * 255)).join(" ")})`;
    const blend = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
    const mostSaturatedHalf = (labs) => average([...labs].sort((a, b) => chroma(b) - chroma(a)).slice(0, Math.ceil(labs.length / 2)));

    // A colour from the cover as one that text can be read on, as RGB.
    function tone(lab, mode, amount = 1) {
        let angle = hue(lab);
        let lightness;
        let saturation;
        if (mode === "light") {
            lightness = 0.865 + 0.105 * lab[0];
            saturation = Math.min(chroma(lab) * 0.62, 0.085);
        } else {
            lightness = 0.17 + 0.2 * lab[0];
            saturation = Math.min(chroma(lab) * 0.75, 0.095);
            // Dark orange is brown and dark yellow olive. Nearer red they still look warm.
            if (angle > 35 && angle < 115) angle = 35 + (angle - 35) * 0.35;
        }
        saturation *= amount;
        const radians = (angle * Math.PI) / 180;
        const at = (c) => fromLab([lightness, c * Math.cos(radians), c * Math.sin(radians)]);
        while (saturation > 0 && at(saturation).some((v) => v < 0 || v > 1)) saturation -= 0.003;
        return at(Math.max(0, saturation));
    }

    // The cover cut into a grid: the more saturated half of each square, averaged.
    function squares(labs, columns, rows) {
        const span = (i, n) => [Math.floor((i * SIZE) / n), Math.max(Math.floor((i * SIZE) / n) + 1, Math.floor(((i + 1) * SIZE) / n))];
        return times(rows, (row) =>
            times(columns, (column) => {
                const [left, right] = span(column, columns);
                const [top, bottom] = span(row, rows);
                return mostSaturatedHalf(labs.filter((_, i) => i % SIZE >= left && i % SIZE < right && i >= top * SIZE && i < bottom * SIZE));
            })
        );
    }

    // Its colours, most used first, as {lab, count}. With `follow`, each group's
    // centre moves to its average as it grows, and a pixel joins the nearest.
    function groups(labs, near, follow) {
        const found = [];
        for (const lab of labs) {
            const close = found.filter((g) => distance(lab, g.lab) < near);
            const group = follow ? close.sort((a, b) => distance(lab, a.lab) - distance(lab, b.lab))[0] : close[0];
            if (!group) {
                found.push({ lab, sum: lab, count: 1 });
                continue;
            }
            group.count++;
            group.sum = group.sum.map((v, i) => v + lab[i]);
            if (follow) group.lab = group.sum.map((v) => v / group.count);
        }
        return found.sort((a, b) => b.count - a.count);
    }

    // How many of 12 hues have a fair share of its colour: none for a muted cover.
    function countHues(labs) {
        const weights = Array(12).fill(0);
        let total = 0;
        for (const lab of labs) {
            const saturation = chroma(lab);
            if (saturation <= 0.04) continue;
            weights[Math.floor(((hue(lab) + 360) % 360) / 30)] += saturation;
            total += saturation;
        }
        return total / COUNT > 0.03 ? weights.filter((w) => w > 0.07 * total).length : 0;
    }

    function measure(labs) {
        const edge = labs.filter((_, i) => [i % SIZE, Math.floor(i / SIZE)].some((v) => v < 3 || v >= SIZE - 3));
        const middle = edge.length >> 1;
        const behind = [0, 1, 2].map((i) => edge.map((lab) => lab[i]).sort((a, b) => a - b)[middle]);
        const saturations = squares(labs, 8, 4).flat().map(chroma);
        const flattest = groups(labs, 0.045, false).slice(0, 3);
        return {
            behind,
            lightness: average(labs)[0],
            plainEdge: edge.filter((lab) => distance(lab, behind) < 0.07).length / edge.length,
            subject: labs.filter((lab) => distance(lab, behind) > 0.13).length / COUNT,
            colourChange: Math.max(...saturations) - Math.min(...saturations),
            halves: distance(average(labs.slice(0, COUNT / 2)), average(labs.slice(COUNT / 2))),
            flat: flattest.reduce((sum, g) => sum + g.count, 0) / COUNT,
            hues: countHues(labs),
        };
    }

    function choose(cover, mode) {
        const plain = cover.plainEdge >= PLAIN_EDGE && cover.subject >= SUBJECT;
        const split = cover.halves >= HALVES_DIFFER && cover.hues <= FEW_HUES;
        if (plain && cover.colourChange >= COLOUR_CHANGE) {
            if (mode === "dark" || cover.lightness > DARK_COVER) return "glass";
            return split ? "waves" : "blocks";
        }
        if (plain || split) return "waves";
        if (cover.hues >= MANY_HUES || (cover.flat >= FLAT && cover.subject >= FLAT_SUBJECT)) return "blocks";
        return "glow";
    }

    // --- Drawing ---

    const n = (v) => +v.toFixed(1);
    const rect = (x, y, w, h, fill, extra = "") => `<rect x="${n(x)}" y="${n(y)}" width="${n(w)}" height="${n(h)}" fill="${fill}" ${extra}/>`;
    const svg = (x, y, w, h, inside, style = "") =>
        `<svg class="cover-shape" viewBox="${n(x)} ${n(y)} ${n(w)} ${n(h)}" preserveAspectRatio="none" style="${style}">${inside}</svg>`;

    // The cover's rows, joined into bands of similar ones, as {rows, lab}.
    function bandsOf(labs) {
        const rows = times(SIZE, (y) => average(labs.slice(y * SIZE, (y + 1) * SIZE)));
        const bands = rows.map((lab) => ({ rows: 1, lab }));
        const [fewest, most] = BANDS;
        while (bands.length > fewest) {
            // Joining two small or similar ones loses the least.
            const losses = bands.slice(1).map((b, i) => (distance(bands[i].lab, b.lab) ** 2 * bands[i].rows * b.rows) / (bands[i].rows + b.rows));
            const least = Math.min(...losses);
            if (bands.length <= most && least > SAME_BAND) break;
            const at = losses.indexOf(least);
            const [a, b] = bands.slice(at, at + 2);
            bands.splice(at, 2, { rows: a.rows + b.rows, lab: blend(a.lab, b.lab, b.rows / (a.rows + b.rows)) });
        }
        return bands;
    }

    // The curved edges between them, as {y, swell, colour, lines}: each is a few
    // lines close together, to soften it, as [distance from y, colour below].
    function edgesOf(bands, mode, height) {
        const LINES = 4;
        const colours = bands.map((band) => tone(band.lab, mode));
        const heights = bands.map((band) => (band.rows / SIZE) * height);
        let y = 0;
        return bands.slice(1).map((_, i) => {
            y += heights[i];
            const swell = 2 * Math.min(height * 0.05, heights[i] * 0.45, heights[i + 1] * 0.45) * (i % 2 ? -1 : 1);
            const lines = times(LINES, (line) => [(line - (LINES - 1) / 2) * height * 0.018, css(blend(colours[i], colours[i + 1], (line + 1) / LINES))]);
            return { y, swell, colour: css(colours[i + 1]), lines };
        });
    }

    // One wave of an edge, from x at the height y.
    const wave = (x, y, length, swell) =>
        `C${n(x + length * 0.17)} ${n(y - swell)} ${n(x + length * 0.33)} ${n(y - swell)} ${n(x + length / 2)} ${n(y)}` +
        `S${n(x + length * 0.83)} ${n(y + swell)} ${n(x + length)} ${n(y)}`;

    function waves({ bands }, mode, width, height) {
        const edges = edgesOf(bands, mode, height).flatMap(({ y, swell, lines }) =>
            lines.map(([from, colour]) => `<path fill="${colour}" d="M0 ${n(y + from)}${wave(0, y + from, width, swell)}V${n(height)}H0Z"/>`)
        );
        return svg(0, 0, width, height, rect(0, 0, width, height, css(tone(bands[0].lab, mode))) + edges.join(""));
    }

    // Its main colours as [x, y, width, height, colour]: the page, then three shapes
    // on it. They run past the edges of the page, or the blur would show it there.
    function blocksOf(main, mode, width, height, pastX, pastY) {
        const share = (i) => (main[i] ? main[i].count / COUNT : 0);
        const colour = (i) => tone((main[i] || main[0]).lab, mode);
        const second = Math.min(0.46, Math.max(0.22, share(1) + 0.08));
        const third = Math.min(0.5, Math.max(0.2, share(2) + 0.14));
        const fourth = main[3] ? colour(3) : colour(1);
        const left = width * (1 - second);
        const top = height * (1 - third);
        const page = [-pastX, -pastY, width + 2 * pastX, height + 2 * pastY, colour(0)];
        if (width > height) {
            return [
                page,
                [left, -pastY, width - left + pastX, height + 2 * pastY, colour(1)],
                [-pastX, top, left * 0.62 + pastX, height - top + pastY, colour(2)],
                [left, top, width * second * 0.45, height - top + pastY, fourth],
            ];
        }
        return [
            page,
            [-pastX, -pastY, width + 2 * pastX, height * second + pastY, colour(1)],
            [width * 0.55, top, width * 0.45 + pastX, height - top + pastY, colour(2)],
            [-pastX, top, width * 0.2 + pastX, height - top + pastY, fourth],
        ];
    }

    const blurOf = (width, height) => Math.min(width, height) * 0.085;

    function blocks({ main }, mode, width, height) {
        const blur = blurOf(width, height);
        const past = blur * 3;
        const shapes = blocksOf(main, mode, width, height, past, past).map(([x, y, w, h, colour]) => rect(x, y, w, h, css(colour)));
        const [w, h] = [width + 2 * past, height + 2 * past];
        const place = `left: ${n(-past)}px; top: ${n(-past)}px; width: calc(100% + ${n(2 * past)}px); height: calc(100% + ${n(2 * past)}px)`;
        return svg(-past, -past, w, h, shapes.join(""), `${place}; filter: blur(${n(blur)}px)`);
    }

    let drawn = 0; // so no two drawings share an id

    // The squares' size on the page, and their colours in rows.
    function squaresOf(labs, mode, width, height) {
        const columns = width >= 700 ? 8 : 4;
        const square = width / columns;
        const colours = squares(labs, columns, Math.ceil(height / square)).map((row) => row.map((lab) => tone(lab, mode, 0.9)));
        return { columns, square, colours };
    }

    function glass({ labs, behind }, mode, width, height) {
        const { columns, square, colours } = squaresOf(labs, mode, width, height);
        const id = `cover-glass-${++drawn}`;
        // Each column of squares as a gradient down the page, the first and last twice.
        const gradients = times(columns + 2, (i) => {
            const column = Math.min(columns - 1, Math.max(0, i - 1));
            const stops = colours.map((row, y) => `<stop offset="${Math.min(1, ((y + 0.5) * square) / height).toFixed(3)}" stop-color="${css(row[column])}"/>`);
            return `<linearGradient id="${id}-${i}" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="${n(height)}">${stops.join("")}</linearGradient>`;
        });
        const across =
            `<linearGradient id="${id}-across"><stop offset="0" stop-color="#000"/><stop offset="1" stop-color="#fff"/></linearGradient>` +
            `<mask id="${id}-mask" maskContentUnits="objectBoundingBox" x="0" y="0" width="1" height="1"><rect width="1" height="1" fill="url(#${id}-across)"/></mask>`;
        // Two ribs to a square, each going from the column before it to the one after.
        const rib = square / 2;
        const ribs = times(columns * 2, (i) => {
            const column = i >> 1;
            const fill = (which) => `url(#${id}-${which})`;
            return rect(i * rib, 0, rib + 1.5, height, fill(column)) + rect(i * rib, 0, rib + 1.5, height, fill(column + 2), `mask="url(#${id}-mask)"`);
        });
        const base = rect(0, 0, width, height, css(tone(behind, mode, 0.9)));
        return svg(0, 0, width, height, `<defs>${gradients.join("")}${across}</defs>${base}${ribs.join("")}`);
    }

    // --- Drawing for the full-screen view ---
    //
    // Everything that moves is an element of its own, that's only slid about, which
    // even a TV can do smoothly. Distances are in units, as in full_screen.css, of
    // which the shorter side of the screen has 1080. Nothing is drawn much larger
    // than can come into view, as it all has to be held in memory. Blurs are worked
    // out once, as small pictures that are stretched: the browser's own blurs are
    // done again for every frame, which froze a large screen.

    // `inside` is HTML or an element. `data` is for follow_mouse.js, which moves
    // what it's on as well.
    function part(className, x, y, w, h, style, inside = "", data = {}) {
        const element = document.createElement("div");
        element.className = className;
        element.style.cssText = `left: ${n(x)}px; top: ${n(y)}px; width: ${n(w)}px; height: ${n(h)}px; ${style}`;
        if (typeof inside === "string") element.innerHTML = inside;
        else element.append(...[inside].flat());
        Object.assign(element.dataset, data);
        return element;
    }

    // How far through a blurred edge something is, from 0 to 1, when it's `past` it.
    const blurred = (past, blur) => 0.5 + 0.5 * Math.tanh((1.2 * past) / blur);

    // A picture with a pixel for about every third of its blur, stretched to fill
    // what it's in. paint(x, y) is [red, green, blue, opacity], each from 0 to 1.
    function picture(w, h, blurX, blurY, paint) {
        const canvas = document.createElement("canvas");
        canvas.width = Math.ceil((w * 3) / blurX);
        canvas.height = Math.ceil((h * 3) / blurY);
        const context = canvas.getContext("2d");
        const image = context.createImageData(canvas.width, canvas.height);
        for (let i = 0; i < canvas.width * canvas.height; i++) {
            const across = (i % canvas.width) + 0.5;
            const down = Math.floor(i / canvas.width) + 0.5;
            const colour = paint((across * w) / canvas.width, (down * h) / canvas.height);
            colour.forEach((v, c) => (image.data[i * 4 + c] = Math.round(v * 255)));
        }
        context.putImageData(image, 0, 0);
        return canvas;
    }

    // Each edge rolls sideways at its own speed, every other one to the left.
    function movingWaves({ bands }, width, height, unit) {
        const ROLLS = [52, 71, 60, 80, 66]; // seconds
        const BOBS = [13, 17, 15, 19, 14];
        const PUSHED = [1, 0.72, 0.86, 0.6, 0.78]; // by the mouse
        const length = width * 1.25;
        const across = width + length; // so there's always a page's worth to the right
        const edges = edgesOf(bands, "dark", height).map(({ y, swell, colour, lines }, i) => {
            // The top of the strip that has the curves in, and half its height.
            const half = Math.abs(swell) + height * 0.03;
            const curves = lines.map(
                ([from, below]) => `<path fill="${below}" d="M0 ${n(half + from)}${wave(0, half + from, length, swell)}${wave(length, half + from, length, swell)}V${n(half * 2)}H0Z"/>`
            );
            const strip = `<svg width="${n(across)}" height="${n(half * 2)}">${curves.join("")}</svg>`;
            const left = i % 2 === 0;
            const roll = `--by: ${(-100 * length) / across}%; animation-duration: ${ROLLS[i]}s; animation-delay: ${-11 * (i + 1)}s; animation-direction: ${left ? "normal" : "reverse"}`;
            // Below it's all one colour, down past the bottom of the page.
            const below = part("", 0, half * 2 - 1, width, height - y - half + 60 * unit + 1, `background: ${colour}`);
            return part(
                "fs-bob",
                0,
                y - half,
                width,
                half * 2,
                `animation-duration: ${BOBS[i]}s; animation-delay: ${-3 * (i + 1)}s`,
                [below, part("fs-roll", 0, 0, across, half * 2, roll, strip, { roll: left ? -PUSHED[i] : PUSHED[i] })],
                { lean: `0 ${7.5 + 3 * i} 0` }
            );
        });
        return [part("", 0, 0, width, height, `background: ${css(tone(bands[0].lab, "dark"))}`), ...edges];
    }

    // Each shape floats on a path of its own.
    function movingBlocks({ main }, width, height, unit) {
        const LEANS = ["42 18 0.14", "105 48 0.3", "72 36 0.22"];
        const blur = blurOf(width, height);
        const fade = blur * 3; // how far the blur reaches
        const [page, ...shapes] = blocksOf(main, "dark", width, height, fade + 470 * unit, fade + 215 * unit);
        const draw = ([x, y, w, h, colour], i) => {
            const inside = (at, size) => blurred(at - fade, blur) * blurred(size + fade - at, blur);
            const shape = picture(w + 2 * fade, h + 2 * fade, blur, blur, (atX, atY) => [...colour, inside(atX, w) * inside(atY, h)]);
            return part(`fs-float-${i + 1}`, x - fade, y - fade, w + 2 * fade, h + 2 * fade, "", shape, { lean: LEANS[i] });
        };
        return [part("", 0, 0, width, height, `background: ${css(page[4])}`), ...shapes.map(draw)];
    }

    // The ribs drift, and each is a window on to a narrow copy of the squares that
    // slides about behind it.
    function movingGlass({ labs }, width, height, unit) {
        const NARROWER = 4;
        const [w, h] = [width * 1.2, height * 1.2]; // room to drift in
        const { columns, square, colours } = squaresOf(labs, "dark", w, h);
        const narrow = square / NARROWER;
        const rib = square / 2;
        const [blurX, blurY] = [narrow * 0.21, square * 0.22];
        // How far the copy can slide.
        const [reachX, reachY] = [90 * unit, 85 * unit];
        const [seenWidth, seenHeight] = [rib + 2 * reachX, h + 2 * reachY];
        // The colour at a place in a row, or down some colours: the first and last go on for ever.
        const along = (list, at, size, blur) =>
            list.slice(1).reduce((colour, next, i) => blend(colour, next, blurred(at - (i + 1) * size, blur)), list[0]);
        const rows = new Map(); // each row's colour at x, as every y needs them
        const copy = picture(columns * narrow + seenWidth, seenHeight, blurX, blurY, (x, y) => {
            if (!rows.has(x)) rows.set(x, colours.map((row) => along(row, x - seenWidth / 2, narrow, blurX)));
            return [...along(rows.get(x), y - reachY, square, blurY), 1];
        });
        const scale = copy.width / (columns * narrow + seenWidth);
        const ribs = times(columns * 2, (i) => {
            const seen = document.createElement("canvas");
            seen.width = Math.ceil(seenWidth * scale);
            seen.height = copy.height;
            const left = ((i + 0.5) * rib) / NARROWER;
            seen.getContext("2d").drawImage(copy, left * scale, 0, seenWidth * scale, copy.height, 0, 0, seen.width, seen.height);
            return part("fs-rib", i * rib, 0, rib + 0.5, h, "", part("fs-slide", -reachX, -reachY, seenWidth, seenHeight, "", seen, { lean: "21 18 0.05" }));
        });
        return [part("fs-drift", (width - w) / 2, (height - h) / 2, w, h, "", ribs, { lean: "-18 -7.5 0" })];
    }

    const MOVING = { waves: movingWaves, blocks: movingBlocks, glass: movingGlass, glow: () => [] };

    const KINDS = { waves, blocks, glass, glow: () => "" };

    return (pixels) => {
        const labs = times(COUNT, (i) => toLab([0, 1, 2].map((c) => pixels[i * 4 + c] / 255)));
        const measured = measure(labs);
        const pick = (mode) => {
            const best = choose(measured, mode);
            return off.includes(best) ? "glow" : best;
        };
        const kind = { light: pick("light"), dark: pick("dark") };
        if (kind.light === "glow" && kind.dark === "glow") return null;
        const cover = { labs, behind: measured.behind, bands: bandsOf(labs), main: groups(labs, 0.09, true) };
        const draw = (mode, width, height) => KINDS[kind[mode]](cover, mode, width, height);
        const moving = (width, height) => {
            const unit = Math.min(width, height) / 1080;
            const element = document.createElement("div");
            element.className = "fs-moving";
            element.style.setProperty("--unit", `${unit.toFixed(4)}px`);
            element.append(...MOVING[kind.dark](cover, width, height, unit));
            return element;
        };
        return Object.assign(draw, { kind, moving });
    };
})();
