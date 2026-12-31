"""A1 mini-style open printer emblem shared by the app icons and home card."""

from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

CYAN = (0, 229, 255)
GREEN = (92, 247, 151)
DARK = (10, 18, 32, 255)


def _mix(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


@lru_cache(maxsize=24)
def _render(size: int, frame: int = 0, animated: bool = False, tile: bool = True) -> Image.Image:
    # Use a moderate supersampling factor to keep animation light on the CM0.
    canvas = 256 if tile else 160
    ss = 2 if size > 96 else 2
    W = canvas * ss
    unit = W / 256.0

    # Original artwork bounds: x 27..222, y 55..226.
    # Center it and enlarge slightly now that the spool is gone.
    scale = 1.06 if tile else 1.24

    def X(x):
        return (128 + (x - 124.5) * scale) * unit

    def Y(y):
        return (128 + (y - 140.5) * scale) * unit

    def box(b):
        return (X(b[0]), Y(b[1]), X(b[2]), Y(b[3]))

    def pts(p):
        return [(X(x), Y(y)) for x, y in p]

    phase = frame / 12.0
    pulse = 0.5 + 0.5 * math.sin(phase * math.tau) if animated else 0.65

    art = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    a = ImageDraw.Draw(art)
    small = size <= 96
    body = (63, 185, 145, 255)
    top = (125, 235, 177, 255)
    edge = (160, 255, 207)
    sw = 4 if small else 2.5

    def width(w):
        return max(1, round(w * scale * unit))

    def line(p, col=edge, w=sw, draw=a):
        draw.line(pts(p), fill=tuple(col) if len(col) == 4 else (*col, 255),
                  width=width(w), joint="curve")

    def poly(p, fill, col=edge, w=sw):
        a.polygon(pts(p), fill=fill)
        if col:
            line(list(p) + [p[0], p[1]], col, w)

    def rect(b, fill, col=edge, r=4, w=sw):
        a.rounded_rectangle(box(b), radius=max(1, r * scale * unit), fill=fill,
                            outline=(*col, 255) if col else None, width=width(w))

    def ell(b, fill, draw=a):
        draw.ellipse(box(b), fill=fill)

    # Base and empty print bed
    poly([(39, 190), (56, 178), (209, 178), (222, 190), (222, 220), (207, 226), (39, 226)], body)
    rect((43, 174, 154, 185), (18, 77, 78, 255), None, 2)
    rect((78, 183, 119, 194), (26, 110, 103, 255), None, 2)
    poly([(37, 164), (52, 155), (153, 155), (158, 172), (37, 172)], DARK, CYAN, 4 if small else 3)

    # Right-hand vertical column and cantilevered arm
    rect((174, 58, 201, 192), body, edge, 5)
    if not small:
        line([(187, 121), (187, 181)], (24, 111, 102), 3)
    rect((27, 80, 185, 96), body, edge, 4)
    line([(33, 96), (29, 112), (43, 112)], edge, 6 if small else 4)
    rect((163, 73, 211, 108), top, edge, 5)

    if animated:
        # Scanning light travels along the horizontal arm.
        t = 0.5 - 0.5 * math.cos(phase * math.tau)
        sx = 35 + t * 120
        line([(sx, 88), (min(sx + 12, 160), 88)], (210, 255, 250), 3.5)

    # Fixed toolhead with pulsing nozzle and fan light
    rect((106, 55, 124, 68), body, edge, 2)
    rect((91, 65, 134, 110), top, edge, 6)
    ell((103, 77, 123, 97), DARK)
    ell((109, 83, 117, 91), (*_mix((0, 135, 155), CYAN, pulse), 255))
    nozzle = _mix((220, 130, 55), (255, 235, 155), pulse)
    poly([(105, 110), (121, 110), (113, 120)], (*nozzle, 255), None)

    # Front-right touchscreen
    poly([(153, 192), (204, 192), (199, 218), (145, 218)], DARK, edge, 3)
    screen_on = not animated or frame not in (10, 11)
    line([(159, 204), (177, 204)], CYAN if screen_on else (15, 85, 100), 4, )
    if not small:
        line([(182, 204), (193, 204)], GREEN if screen_on else (20, 100, 80), 4)

    # Soft bloom from the artwork itself
    bloom_small = art.resize((max(1, W // 4), max(1, W // 4)), Image.Resampling.BILINEAR)
    alpha = bloom_small.getchannel("A")
    tint = Image.new("RGBA", bloom_small.size, (*GREEN, 0))
    tint.putalpha(alpha.point(lambda v: int(v * 0.48)))
    tint = tint.filter(ImageFilter.GaussianBlur(max(1, W / 4 / 64)))
    bloom = tint.resize((W, W), Image.Resampling.BILINEAR)

    if animated and pulse > 0.05:
        nl = Image.new("RGBA", bloom_small.size, (0, 0, 0, 0))
        nd = ImageDraw.Draw(nl)
        k = 0.25
        nd.ellipse(tuple(v * k for v in box((102, 108, 124, 131))),
                   fill=(255, 190, 80, int(180 * pulse)))
        nl = nl.filter(ImageFilter.GaussianBlur(max(1, W / 4 / 100)))
        bloom = Image.alpha_composite(bloom, nl.resize((W, W), Image.Resampling.BILINEAR))

    if tile:
        bg = Image.new("RGBA", (W, W), (0, 0, 0, 0))
        d = ImageDraw.Draw(bg)
        for y in range(W):
            t = y / W
            d.line((0, y, W, y), fill=(int(12 - 5 * t), int(25 - 10 * t), int(42 - 18 * t), 255))
        grid = Image.new("RGBA", (W, W), (0, 0, 0, 0))
        gd = ImageDraw.Draw(grid)
        step = 32 if small else 20
        for q in range(0, 257, step):
            gd.line((q * unit, 0, q * unit, W), fill=(*GREEN, 22), width=max(1, round(unit)))
            gd.line((0, q * unit, W, q * unit), fill=(*GREEN, 22), width=max(1, round(unit)))
        if not small:
            for y in range(0, 256, 4):
                gd.line((0, y * unit, W, y * unit), fill=(0, 0, 0, 38), width=max(1, round(unit)))
        bg = Image.alpha_composite(bg, grid)
    else:
        bg = Image.new("RGBA", (W, W), (0, 0, 0, 0))

    bg = Image.alpha_composite(bg, bloom)
    bg = Image.alpha_composite(bg, art)

    if tile:
        mask = Image.new("L", (W, W), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (4 * unit, 4 * unit, 252 * unit, 252 * unit), radius=55 * unit, fill=255)
        bg.putalpha(mask)
        ImageDraw.Draw(bg).rounded_rectangle(
            (5 * unit, 5 * unit, 251 * unit, 251 * unit), radius=54 * unit,
            outline=tuple(int(c * .43 + 8) for c in GREEN) + (255,),
            width=max(1, round((5 if small else 3) * unit)))
    return bg.resize((size, size), Image.Resampling.LANCZOS)


def draw_bamboo_emblem(
    base: Image.Image,
    cx: float,
    cy: float,
    size: float,
    phase: float = 0.2,
    small: bool = False,
) -> None:
    """Draw the transparent animated printer without adding a surrounding ring."""
    n = max(8, int(round(size)))
    frame = int((phase % 1.0) * 12) % 12
    emblem = _render(n, frame, True, False)
    pos = (int(round(cx - n / 2)), int(round(cy - n / 2)))
    if base.mode == "RGBA":
        base.alpha_composite(emblem, dest=pos)
    else:
        base.paste(emblem, pos, emblem)


def make_app_icon(size: int) -> Image.Image:
    """Render a square cyber icon (256 or 90) with no text."""
    return _render(int(size), 0, False, True).copy()
