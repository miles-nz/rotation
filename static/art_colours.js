// Picks the main colours out of a cover, for the background of the homepage
// (and the menu and notifications over it) and the selected buttons on it.
//
// artColours(url) resolves to {light: [css, css, css], dark: [...], glow: null
// or [css, css], button: {light: css, dark: css}, dot: {light: css, dark: css},
// onDot: {light: css, dark: css}, theme: "light", "dark" or "system"}, onDot being
// black or white to write on the dot's colour, or null for a cover that can't be read.
// theme is for the Album cover theme: "system" is neither light nor dark. pixels are
// the cover shrunk to 32 a side, for art_background.js. One with too little colour for a
// background has only the dot, and one with no colour at all has that as null.
// dot.dark is null if it would be lost among the logo's lines. Covers can be any
// colour at all, so each background colour is kept pale enough (light mode) or
// dark enough (dark mode) for text to stay readable on it: see the text colours
// under .tinted in home.html. The more muted the cover, the closer they are to
// the plain background, and the buttons to grey.
const artColours = (() => {
    const SIZE = 32; // the cover is shrunk to this many pixels a side
    const HUES = 12; // colours this close together count as one
    const LIGHT = 0.62; // the darkest a colour gets in light mode, 0 to 1
    const VIVID = 0.36; // how far from grey a colour gets in light mode, so none glare
    const DARK = 0.08; // the brightest a colour gets in dark mode
    // How forDark changes a colour. Hues are OKLab ones, in degrees.
    const DARK_LIGHTNESS = 0.45;
    const RICHER = 1.5;
    const RICHEST = 0.19;
    const WARM = [35, 115]; // orange to yellow
    const WARM_KEPT = 0.35;
    const PINK = [-15, 35]; // pink to salmon
    const PINK_SHIFT = 25;
    const BLUE = [-160, -60]; // sky blue to indigo
    const BLUE_EXTRA = {
        corner: { lightness: 0.11, luminance: 0.08 },
        middle: { lightness: 0.03, luminance: 0.015 },
    };
    const MURKY = [50, 140]; // orange to lime
    const YELLOW = [70, 116];
    const ENOUGH_YELLOW = 0.1; // of the cover's colour, for the glow
    const ENOUGH_CLEAN = 0.15; // of the cover's colour, to leave out the murky ones

    // Selected buttons: deep in light mode and pale in dark mode, always about
    // as light as this so the label can be read and the button stands out.
    const BUTTON = { light: { lightness: 0.42, most: 0.14 }, dark: { lightness: 0.87, most: 0.1 } };
    const DEEP_WARM = { lightness: 0.5, most: 0.16, kept: 0.15 }; // any darker or less red is brown
    const PALE_YELLOW = { lightness: 0.9, most: 0.13, greenest: 96 }; // any duller or greener is khaki
    const LIME = [115, 142]; // olive when deep, so it's moved to green

    // How light the dot in the logo can be, so it shows up on the page and
    // among the logo's lines.
    const DOT = { light: [0.4, 0.86], dark: [0.55, 1] };
    const BLENDS_IN = 0.15; // OKLab: nearer than this to the lines, the dot is lost
    const DOT_SIZE = 96; // like SIZE, but enough to keep small details vivid
    const SPECK = 18; // pixels: a colour on fewer than this is ignored for the dot
    const GREY = 0.05; // OKLab chroma: if nothing's more saturated, the cover has no colour
    const ALIKE = 0.08; // how far apart two pixels of the same colour can be, in OKLab
    const APART = 30; // degrees: how different in hue the colours it can pick from must be
    const SATURATED = 0.65; // how saturated they must be, compared with the most saturated
    const TINTED = 0.03; // OKLab chroma: a background colour below this looks plain

    // How colourful a cover is, as OKLab chroma: 0 is grey, a strong red 0.25.
    // Below the first number it only gets a FAINT tint, above the second the
    // full colours.
    const STRENGTH = [0.035, 0.12]; // of its coloured parts
    const COVERAGE = [0.005, 0.03]; // averaged over the whole cover
    const FAINT = 0.12;
    const PAGE = { light: [1, 1, 1], dark: [0.07, 0.07, 0.07] }; // --bg in style.css

    // How light the whole cover looks, as its average OKLab lightness: at most
    // the first is a dark cover, at least the second a light one.
    const THEME = [0.45, 0.65];

    const linear = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    const luminance = ([r, g, b]) => 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
    const css = (rgb) => `rgb(${rgb.map((v) => Math.round(v * 255)).join(" ")})`;

    const unlinear = (v) => (v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055);

    // OKLab: lightness, then two axes of colour. Unlike in RGB, one can be
    // changed without the colour seeming to change in another way.
    function toLab(rgb) {
        const [r, g, b] = rgb.map(linear);
        const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
        const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
        const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
        return [
            0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
        ];
    }

    function fromLab([lightness, x, y]) {
        const l = (lightness + 0.3963377774 * x + 0.2158037573 * y) ** 3;
        const m = (lightness - 0.1055613458 * x - 0.0638541728 * y) ** 3;
        const s = (lightness - 0.0894841775 * x - 1.291485548 * y) ** 3;
        return [
            4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
        ].map((v) => (v < 0 ? v : unlinear(v)));
    }

    // A colour as rich as asked for, or as a screen can show at that lightness.
    function richest(lightness, hue, amount) {
        const angle = (hue * Math.PI) / 180;
        const at = (c) => fromLab([lightness, c * Math.cos(angle), c * Math.sin(angle)]);
        while (amount > 0 && at(amount).some((v) => v < 0 || v > 1)) amount -= 0.004;
        return at(Math.max(0, amount));
    }

    const chroma = (rgb) => Math.hypot(...toLab(rgb).slice(1));

    const hueIn = ([, x, y]) => (Math.atan2(y, x) * 180) / Math.PI; // of an OKLab colour
    const hueOf = (rgb) => hueIn(toLab(rgb));

    // 0 up to the first number, 1 from the second, easing in between.
    function ramp(value, [from, to]) {
        const t = Math.min(1, Math.max(0, (value - from) / (to - from)));
        return t * t * (3 - 2 * t);
    }

    // Black or white, whichever is easier to read on a colour.
    const writtenOn = (rgb) => (luminance(rgb) > 0.18 ? "#000" : "#fff");

    const blend = (from, to, t) => from.map((v, i) => v + (to[i] - v) * t);

    // The mix between two colours, as near to `from` as `fits` allows.
    function nearest(from, to, fits) {
        if (fits(from)) return from;
        let low = 0;
        let high = 1;
        const mix = (t) => blend(from, to, t);
        for (let i = 0; i < 12; i++) {
            const middle = (low + high) / 2;
            if (fits(mix(middle))) high = middle;
            else low = middle;
        }
        return mix(high);
    }

    function forLight(rgb) {
        // A dark red mixed with white goes muddy, so it's brightened first.
        const max = Math.max(...rgb);
        const bright = rgb.map((v) => (v / max) * 0.94);
        return nearest(bright, [1, 1, 1], (c) => luminance(c) >= LIGHT && Math.max(...c) - Math.min(...c) <= VIVID);
    }

    // Mixing with black would turn pink maroon and orange brown, so only the
    // lightness is lowered, and the colour made richer to make up for it.
    function forDark(rgb, place) {
        const [lightness, x, y] = toLab(rgb);
        let hue = hueOf(rgb);
        // Even pure, a dark orange is brown and a dark yellow olive. Nearer
        // red they still look warm.
        if (hue > WARM[0] && hue < WARM[1]) hue = WARM[0] + (hue - WARM[0]) * WARM_KEPT;
        // Pink is a light red, but darkened it's just red. Nearer purple it
        // still looks pink.
        else if (hue > PINK[0] && hue < PINK[1]) {
            // Less so towards peach, which is nearer orange.
            hue -= PINK_SHIFT * ramp(lightness, [0.62, 0.75]) * ramp(PINK[1] - hue, [0, 20]);
        }
        // Blue looks dimmer than other colours, so it's allowed to be brighter,
        // most of all in the corners, where there's little text to read.
        const blue = ramp(hue, [BLUE[0], BLUE[0] + 25]) * (1 - ramp(hue, [BLUE[1] - 25, BLUE[1]]));
        const extra = place === 2 ? BLUE_EXTRA.middle : BLUE_EXTRA.corner;
        const rich = Math.min(RICHEST, Math.hypot(x, y) * RICHER);
        return nearest(richest(DARK_LIGHTNESS + extra.lightness * blue, hue, rich), [0, 0, 0], (c) => luminance(c) <= DARK + extra.luminance * blue);
    }

    function forButton({ rgb, strength }, mode) {
        const within = ([from, to]) => hue > from && hue < to;
        let hue = hueOf(rgb);
        let { lightness, most } = BUTTON[mode];
        if (mode === "light" && within(WARM)) {
            ({ lightness, most } = DEEP_WARM);
            hue = WARM[0] + (hue - WARM[0]) * DEEP_WARM.kept;
        } else if (mode === "light" && within(LIME)) {
            hue = LIME[1];
        } else if (mode === "dark" && within(YELLOW)) {
            ({ lightness, most } = PALE_YELLOW);
            hue = Math.min(hue, PALE_YELLOW.greenest);
        }
        return richest(lightness, hue, Math.min(most, chroma(rgb) * RICHER) * strength);
    }

    function lightnessOf(pixels) {
        let total = 0;
        for (let i = 0; i < pixels.length; i += 4) total += toLab([pixels[i] / 255, pixels[i + 1] / 255, pixels[i + 2] / 255])[0];
        return total / (pixels.length / 4);
    }

    function themeFor(pixels) {
        const lightness = lightnessOf(pixels);
        return lightness <= THEME[0] ? "dark" : lightness >= THEME[1] ? "light" : "system";
    }

    const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
    const huesApart = (a, b) => Math.abs(((a - b + 540) % 360) - 180);

    // Up to three of the most saturated colours anywhere on the cover, even if
    // there's too little of them for the background, and not just shades of each
    // other. In OKLab, most saturated first; none if it's all grey.
    function mostSaturated(pixels) {
        const labs = [];
        for (let i = 0; i < pixels.length; i += 4) {
            const lab = toLab([pixels[i] / 255, pixels[i + 1] / 255, pixels[i + 2] / 255]);
            const saturation = Math.hypot(lab[1], lab[2]);
            if (saturation >= GREY) labs.push({ lab, saturation });
        }
        labs.sort((a, b) => b.saturation - a.saturation);
        const picked = [];
        const isNew = (lab) => picked.every((other) => huesApart(hueIn(lab), hueIn(other)) >= APART);
        for (const { lab, saturation } of labs) {
            if (picked.length === 3 || (picked.length && saturation < SATURATED * Math.hypot(picked[0][1], picked[0][2]))) break;
            if (!isNew(lab)) continue;
            const alike = [];
            for (const other of labs) {
                if (distance(other.lab, lab) < ALIKE) alike.push(other.lab);
                if (alike.length === SPECK) break;
            }
            if (alike.length < SPECK) continue;
            const average = lab.map((_, i) => alike.reduce((sum, l) => sum + l[i], 0) / SPECK);
            if (isNew(average)) picked.push(average);
        }
        return picked;
    }

    // The dot in the logo: whichever of those is least like the colours
    // around it. Only hues are compared, as those are always paler or darker.
    function forDot(saturated, around, mode) {
        const hues = around.filter((rgb) => chroma(rgb) >= TINTED).map(hueOf);
        const contrast = (lab) => Math.min(...hues.map((hue) => huesApart(hueIn(lab), hue)));
        const lab = saturated.reduce((a, b) => (contrast(b) > contrast(a) ? b : a));
        const [darkest, lightest] = DOT[mode];
        return richest(Math.min(lightest, Math.max(darkest, lab[0])), hueIn(lab), Math.hypot(lab[1], lab[2]));
    }

    function mainColours(pixels) {
        const groups = new Map();
        const count = pixels.length / 4;
        let total = 0;
        let squares = 0;
        const add = (group, rgb, weight) => {
            group.weight += weight;
            rgb.forEach((v, i) => (group.sum[i] += v * weight));
        };
        for (let i = 0; i < pixels.length; i += 4) {
            const rgb = [pixels[i] / 255, pixels[i + 1] / 255, pixels[i + 2] / 255];
            const colour = chroma(rgb);
            total += colour;
            squares += colour * colour;
            const max = Math.max(...rgb);
            const range = max - Math.min(...rgb);
            if (range < 0.12) continue; // near enough grey
            const [r, g, b] = rgb;
            const sixth = max === r ? ((g - b) / range + 6) % 6 : max === g ? (b - r) / range + 2 : (r - g) / range + 4;
            const hue = Math.round((sixth / 6) * HUES) % HUES;
            if (!groups.has(hue)) groups.set(hue, { weight: 0, sum: [0, 0, 0] });
            add(groups.get(hue), rgb, range); // vivid colours count for more
        }
        const average = (group) => group.sum.map((v) => v / group.weight);
        const best = [...groups].map(([hue, group]) => ({ hue, rgb: average(group), weight: group.weight }));
        best.sort((a, b) => b.weight - a.weight);
        // Leave out specks, which say nothing about how the cover looks.
        const found = best.filter((g) => g.weight > 0.01 * count && g.weight > 0.08 * best[0].weight);
        if (!found.length) return null;
        // Squares over total weighs each pixel by its own colour, so black or
        // white around a vivid picture doesn't make it count as muted.
        const vivid = ramp(squares / total, STRENGTH) * ramp(total / count, COVERAGE);
        const strengthened = (picked) =>
            [0, 1, 2].map((i) => {
                const { rgb } = picked[i % picked.length];
                // A muted colour beside a vivid one is held back too.
                return { rgb, strength: FAINT + (1 - FAINT) * vivid * ramp(chroma(rgb), [0, STRENGTH[1]]) };
            });
        const yellow = found.find((g) => isYellow(g.rgb) && g.weight >= ENOUGH_YELLOW * found.reduce((sum, c) => sum + c.weight, 0));
        const dark = forDarkPage(found);
        if (yellow) {
            // It's over the second colour, so make that the warmer of the two.
            const coldness = (g) => Math.abs(((hueOf(g.rgb) - 60 + 540) % 360) - 180);
            if (coldness(dark[0]) < coldness(dark[1])) [dark[0], dark[1]] = [dark[1], dark[0]];
        }
        return {
            light: strengthened(found.slice(0, 3)),
            dark: strengthened(dark),
            yellow: yellow && strengthened([yellow])[0],
            // The cover's main colour. A murky one is fine when it's pale, but
            // for a deep one it's the main colour of those that aren't.
            button: { light: strengthened([forDarkPage(found)[2]])[0], dark: strengthened([found[0]])[0] },
        };
    }

    function isYellow(rgb) {
        const [lightness, x, y] = toLab(rgb);
        const hue = hueOf(rgb);
        return lightness > 0.65 && Math.hypot(x, y) > 0.09 && hue > YELLOW[0] && hue < YELLOW[1];
    }

    // Yellow is only yellow while it's bright, too bright for white text. So in
    // dark mode it's kept as it is, for a small glow away from the text. Fading
    // through orange stops its edge from going olive.
    function glow({ rgb, strength }) {
        const [lightness, x, y] = toLab(rgb);
        const size = Math.min(0.17, Math.hypot(x, y) * 1.2);
        const at = (light, degrees, amount) => {
            const angle = (degrees * Math.PI) / 180;
            return fromLab([light, amount * Math.cos(angle), amount * Math.sin(angle)]).map((v) => Math.min(1, Math.max(0, v)));
        };
        const bright = Math.min(0.84, Math.max(0.78, lightness));
        const see = (c, alpha) => css(c).replace(")", ` / ${(alpha * strength).toFixed(3)})`);
        return [see(at(bright, Math.min(102, hueOf(rgb)), size), 0.95), see(at(0.62, 52, size), 0.5)];
    }

    // Dark orange and yellow are brown, and dark lime is olive.
    function goesMurky(rgb) {
        const hue = hueOf(rgb);
        return hue > MURKY[0] && hue < MURKY[1];
    }

    // Three colours for dark mode, without the murky ones if there's enough
    // else on the cover. They should differ too: neighbours, like pink and
    // salmon, are easy to tell apart when pale, but look the same when dark.
    function forDarkPage(found) {
        const weigh = (list) => list.reduce((sum, g) => sum + g.weight, 0);
        const clean = found.filter((g) => !goesMurky(g.rgb));
        const left = weigh(clean) >= ENOUGH_CLEAN * weigh(found) ? clean : [...found];
        const apart = (a, b) => Math.min(Math.abs(a.hue - b.hue), HUES - Math.abs(a.hue - b.hue));
        const main = left.shift(); // they're in order, most first
        const picked = [main];
        while (left.length && picked.length < 3) {
            const score = (g) => g.weight * Math.min(2, ...picked.map((p) => apart(g, p))) ** 2;
            left.sort((a, b) => score(b) - score(a));
            picked.push(left.shift());
        }
        // The last one fills the most of the page.
        return [picked[1] || main, picked[2] || main, main];
    }

    const cache = new Map();

    function read(url) {
        return new Promise((resolve) => {
            const image = new Image();
            image.crossOrigin = "anonymous"; // or the browser won't let its pixels be read
            image.onerror = () => resolve(null);
            image.onload = () => {
                try {
                    const pixels = (size, quality = "low") => {
                        const canvas = document.createElement("canvas");
                        canvas.width = canvas.height = size;
                        const context = canvas.getContext("2d", { willReadFrequently: true });
                        context.imageSmoothingQuality = quality;
                        context.drawImage(image, 0, 0, size, size);
                        return context.getImageData(0, 0, size, size).data;
                    };
                    const small = pixels(SIZE);
                    const colours = mainColours(small);
                    const saturated = mostSaturated(pixels(DOT_SIZE));
                    const shown = (mode, fit) => (colours ? colours[mode].map((c, i) => blend(PAGE[mode], fit(c.rgb, i), c.strength)) : []);
                    const light = shown("light", forLight);
                    const dark = shown("dark", forDark);
                    const glowing = colours && colours.yellow ? [colours.yellow.rgb] : [];
                    const button = (mode) => css(forButton(colours.button[mode], mode));
                    // The logo's lines are black in light mode, but this in dark mode.
                    const lines = colours ? [forButton(colours.button.dark, "dark")] : [];
                    const dotOnDark = saturated.length && forDot(saturated, [...dark, ...glowing, ...lines], "dark");
                    const standsOut = lines.every((rgb) => dotOnDark && distance(toLab(rgb), toLab(dotOnDark)) >= BLENDS_IN);
                    const dotOnLight = saturated.length && forDot(saturated, light, "light");
                    resolve({
                        theme: themeFor(small),
                        pixels: pixels(SIZE, "high"), // so none of the cover is skipped over
                        ...(colours && {
                            light: light.map(css),
                            dark: dark.map(css),
                            glow: colours.yellow ? glow(colours.yellow) : null,
                            button: { light: button("light"), dark: button("dark") },
                        }),
                        dot: saturated.length ? { light: css(dotOnLight), dark: standsOut ? css(dotOnDark) : null } : null,
                        onDot: saturated.length ? { light: writtenOn(dotOnLight), dark: standsOut ? writtenOn(dotOnDark) : null } : null,
                    });
                } catch {
                    resolve(null);
                }
            };
            image.src = url;
        });
    }

    const artColours = async (url) => {
        if (!cache.has(url)) {
            const colours = await read(url);
            if (!colours) return null; // not kept, so it's tried again next time
            cache.set(url, colours);
        }
        return cache.get(url);
    };
    return Object.assign(artColours, { toLab, fromLab });
})();
