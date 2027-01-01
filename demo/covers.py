"""Album covers for the test server, drawn rather than downloaded. The named
ones are hard cases for the colours the app takes from a cover."""

from __future__ import annotations

import random
import zlib
from functools import lru_cache
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter

_SIZE = 640

# What's drawn for each: (style, colours), the background colour first.
NAMED = {
    "orange": ("shapes", ["#e4572e", "#f2b134", "#1f6f8b"]),
    "white": ("shapes", ["#ffffff", "#f6f6f6", "#e9e9e9"]),
    "black": ("shapes", ["#000000", "#0b0b0b", "#1a1a1a"]),
    "grey": ("shapes", ["#808080", "#9a9a9a", "#5c5c5c"]),
    "neon": ("bands", ["#00ff66", "#ff00cc", "#ffff00"]),
    "black-with-red": ("speck", ["#050505", "#d40000"]),
    "white-with-blue": ("speck", ["#fdfdfd", "#1a3fd4"]),
    "pale": ("gradient", ["#f7e9ee", "#e6eff8"]),
    "sunset": ("gradient", ["#2b1055", "#ff8a5c"]),
    "sea": ("gradient", ["#012a4a", "#61e8e1"]),
    "flat-yellow": ("flat", ["#ffd400"]),
    "flat-navy": ("flat", ["#0a1340"]),
    "rainbow": ("bands", ["#e40303", "#ff8c00", "#ffed00", "#008026", "#24408e", "#732982"]),
    "busy": ("noise", ["#7a4b2a", "#d8c29d", "#2f4f3a", "#a33b2b", "#1e1e24"]),
    "low-contrast": ("shapes", ["#6b5b53", "#73635a", "#665750"]),
}


def _made_up(name: str) -> tuple[str, list[str]]:
    rng = random.Random(name)
    colours = [f"#{rng.randrange(1 << 24):06x}" for _ in range(4)]
    return rng.choice(["shapes", "bands", "gradient", "noise"]), colours


def _gradient(colours: list[str]) -> Image.Image:
    strip = Image.new("RGB", (1, len(colours)))
    for y, colour in enumerate(colours):
        strip.paste(colour, (0, y, 1, y + 1))
    return strip.resize((_SIZE, _SIZE), Image.Resampling.BICUBIC)


@lru_cache(maxsize=400)
def draw(name: str, size: int) -> bytes:
    """A PNG. The same name always gives the same picture."""
    style, colours = NAMED.get(name) or _made_up(name)
    rng = random.Random(zlib.crc32(name.encode()))
    image = Image.new("RGB", (_SIZE, _SIZE), colours[0])
    canvas = ImageDraw.Draw(image)
    if style == "gradient":
        image = _gradient(colours)
    elif style == "bands":
        height = _SIZE / len(colours)
        for i, colour in enumerate(colours):
            canvas.rectangle((0, i * height, _SIZE, (i + 1) * height), fill=colour)
    elif style == "speck":
        canvas.ellipse((270, 270, 370, 370), fill=colours[1])
    elif style == "noise":
        for _ in range(260):
            x, y, r = rng.randrange(_SIZE), rng.randrange(_SIZE), rng.randrange(15, 90)
            canvas.ellipse((x - r, y - r, x + r, y + r), fill=rng.choice(colours))
        image = image.filter(ImageFilter.GaussianBlur(3))
    elif style == "shapes":
        canvas.rectangle((0, 420, _SIZE, _SIZE), fill=colours[1])
        canvas.ellipse((300, 110, 560, 370), fill=colours[2])
    data = BytesIO()
    image.resize((size, size), Image.Resampling.LANCZOS).save(data, "PNG")
    return data.getvalue()
