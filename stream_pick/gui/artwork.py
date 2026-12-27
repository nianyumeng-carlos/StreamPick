"""Live room artwork. Only the GUI thread creates Tk images."""
from __future__ import annotations

import io
import math
import random
from functools import lru_cache
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageOps, ImageTk

# Decorative backgrounds for rooms without a cover, independent of live data.
SKIES = (
    ("#372653", "#ee8583", "#ffdfab", "#22162f"),
    ("#123458", "#62c8cb", "#d3f6e6", "#0f203a"),
    ("#443879", "#b999dc", "#ffddcb", "#232045"),
    ("#243f7b", "#71a8eb", "#fff1d6", "#102049"),
    ("#472e47", "#e9a265", "#ffedbb", "#2b1c33"),
    ("#1b2445", "#797dbd", "#dde9ff", "#151730"),
)


@lru_cache(maxsize=len(SKIES))
def landscape(index: int) -> Image.Image:
    sky, horizon, sun, ink = SKIES[index]
    width, height = 1440, 760
    rng = random.Random(index)
    gradient = Image.linear_gradient("L").resize((width, height))
    art = ImageOps.colorize(gradient, sky, horizon, whitepoint=162)
    brush = ImageDraw.Draw(art, "RGBA")
    x, y = 940 + rng.randint(-130, 130), 350
    for r in range(240, 99, -6):
        brush.ellipse((x-r, y-r, x+r, y+r), sun+"04")
    brush.ellipse((x-94, y-94, x+94, y+94), sun)
    for i in range(75):
        px, py = rng.randrange(width), rng.randrange(100, 320)
        brush.ellipse((px, py, px+2, py+2), sun+"70")
    for layer in range(5):
        points = [(0, height)]
        phase = rng.random()*6
        for px in range(0, width+1, 3):
            offset = 46*math.sin(px/210 + phase) + 25*math.sin(px/122 + layer)
            offset += (12*math.sin(px/45 + phase) + rng.random()*3) * (1-layer/5)
            points.append((px, 404 + layer*42 + offset))
        brush.polygon(points + [(width, height)], ink+("37", "48", "70", "96", "d0")[layer])
    return art


def glyph(parent, name, color):
    """Small action icons, cached for the lifetime of a Tk root."""
    root = parent.winfo_toplevel()
    if not hasattr(root, "_glyphs"):
        root._glyphs = {}
    key = (name, color)
    if key not in root._glyphs:
        icon = Image.new("RGBA", (84, 64))
        brush = ImageDraw.Draw(icon)
        if name == "cut":
            for y in (14, 49):
                brush.ellipse((4, y-11, 26, y+11), outline=color, width=6)
            brush.line((22, 21, 59, 56), color, 6)
            brush.line((22, 42, 59, 7), color, 6)
        elif name == "stop":
            brush.rounded_rectangle((10, 10, 53, 53), 9, color)
        elif name == "record":
            brush.ellipse((10, 10, 53, 53), color)
        elif name == "upload":
            brush.line((7, 38, 7, 55, 56, 55, 56, 38), color, 6)
            brush.line((32, 40, 32, 6), color, 6)
            brush.line((15, 24, 32, 6, 49, 24), color, 6)
        elif name == "rooms":
            brush.rounded_rectangle((4, 15, 60, 57), 10, outline=color, width=6)
            brush.line((18, 3, 31, 16, 45, 3), color, 5)
            brush.line((14, 36, 24, 36, 29, 27, 35, 45, 40, 36, 50, 36), color, 5)
        elif name == "review":
            brush.rounded_rectangle((4, 12, 60, 60), 9, outline=color, width=5)
            brush.line((5, 26, 60, 26), color, 5)
            for x in (18, 46):
                brush.line((x, 4, x, 17), color, 6)
                brush.line((x-4, 42, x+4, 42), color, 7)
        elif name == "studio":
            brush.rounded_rectangle((4, 17, 60, 58), 9, outline=color, width=6)
            brush.polygon((25, 26, 25, 49, 45, 37), color)
            brush.line((13, 6, 50, 6), color, 6)
        size = max(16, int(root.winfo_fpixels("0.15i")))
        root._glyphs[key] = ImageTk.PhotoImage(
            icon.resize((size*21//16, size), Image.Resampling.LANCZOS), master=root)
    return root._glyphs[key]


def load_cover(manager, url: str) -> Image.Image | None:
    if url.startswith("//"):
        url = "https:" + url
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    raw = manager.client().fetch_bytes(url)
    if not raw or len(raw) > 10 * 1024**2:
        return None
    with Image.open(io.BytesIO(raw)) as image:
        if image.width * image.height > 16_000_000:
            return None
        image.thumbnail((1280, 800))
        return image.convert("RGB")


def rounded(source, size, radius=9, shade=False):
    w, h = size
    art = ImageOps.fit(source, size, Image.Resampling.BILINEAR)
    if shade:
        fade = Image.new("L", (1, h))
        fade.putdata([int(140 * max(0, 1-y/(h*.35))**2 + 190 * max(0, 1-(h-y)/(h*.45))**2)
                      for y in range(h)])
        art.paste((10, 12, 27), (0, 0, w, h), fade.resize(size))
    mask = Image.new("L", (w*2, h*2))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w*2-1, h*2-1), radius*2, 255)
    art.putalpha(mask.resize(size, Image.Resampling.LANCZOS))
    return art
