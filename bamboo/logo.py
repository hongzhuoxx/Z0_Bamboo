"""Cyberpunk bamboo + 3D printer HUD emblem for Z0_Bamboo (home card & icons)."""

from __future__ import annotations

import math
from PIL import Image, ImageDraw

CYAN = (0, 240, 255)
MAGENTA = (255, 42, 109)
GREEN = (52, 211, 153)
BAMBOO = (34, 211, 138)
AMBER = (255, 160, 50)
BG_DARK = (11, 15, 28)


def draw_bamboo_emblem(
    base: Image.Image,
    cx: float,
    cy: float,
    size: float,
    phase: float = 0.2,
    small: bool = False,
) -> None:
    """Draw the Z0_Bamboo cyber printer + bamboo HUD emblem centered at (cx, cy)."""
    ss = 3 if size >= 64 else 4
    w, h = base.size
    layer = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    k = (size / 100.0) * ss
    boost = 1.35 if small else 1.0

    def P(x: float, y: float) -> tuple[float, float]:
        return (cx * ss + x * k, cy * ss + y * k)

    def lw(v: float) -> int:
        return max(1, int(round(v * k * boost)))

    cy_a = CYAN + (255,)
    mg_a = MAGENTA + (255,)
    gr_a = GREEN + (255,)
    bm_a = BAMBOO + (255,)

    # Outer HUD ring
    r = 46.5
    d.ellipse([*P(-r, -r), *P(r, r)], outline=(0, 210, 255, 185), width=lw(1.6))

    # Rotating accent arcs
    rr = 41.0
    rot = phase * 360.0
    d.arc([*P(-rr, -rr), *P(rr, rr)], 205 + rot, 325 + rot, fill=mg_a, width=lw(2.3))
    d.arc([*P(-rr, -rr), *P(rr, rr)], 25 + rot, 135 + rot, fill=gr_a, width=lw(2.3))

    # HUD ticks
    for deg in range(0, 360, 20):
        ang = math.radians(deg + phase * 36.0)
        r0 = 42.5 if deg % 60 == 0 else 44.0
        d.line(
            [
                cx * ss + r0 * k * math.cos(ang),
                cy * ss + r0 * k * math.sin(ang),
                cx * ss + 46.0 * k * math.cos(ang),
                cy * ss + 46.0 * k * math.sin(ang),
            ],
            fill=(0, 220, 255, 145),
            width=lw(0.8),
        )

    # Stylized cyber bamboo stalks on left & right of the printer cube
    for sx, flip in ((-31.5, -1), (31.5, 1)):
        for y0, y1 in ((-20, -6), (-4, 10), (12, 24)):
            d.rounded_rectangle(
                [*P(sx - 2.2, y0), *P(sx + 2.2, y1)],
                radius=max(1, int(1.2 * k)),
                fill=(18, 48, 42, 235),
                outline=bm_a,
                width=lw(1.1),
            )
        # Bamboo node rings
        for ny in (-5, 11):
            d.line([*P(sx - 3.2, ny), *P(sx + 3.2, ny)], fill=(120, 255, 195, 255), width=lw(1.2))
        # Cyber leaf
        lx = sx + flip * 2.5
        d.polygon(
            [P(lx, -16), P(lx + flip * 8.5, -24), P(lx + flip * 5.0, -13)],
            fill=(52, 211, 153, 210),
            outline=(150, 255, 210, 255),
        )

    # CoreXY 3D printer frame
    d.rounded_rectangle(
        [*P(-22, -23), *P(22, 24)],
        radius=max(1, int(3.0 * k)),
        fill=(14, 20, 36, 235),
        outline=cy_a,
        width=lw(2.1),
    )
    # Gantry rail
    d.line([*P(-18, -14), *P(18, -14)], fill=(0, 240, 255, 230), width=lw(1.4))
    # Moving toolhead
    hx = 6.0 * math.sin(phase * math.tau)
    d.rounded_rectangle(
        [*P(hx - 5.5, -18.5), *P(hx + 5.5, -8.0)],
        radius=max(1, int(1.5 * k)),
        fill=(24, 30, 50, 255),
        outline=mg_a,
        width=lw(1.5),
    )
    # Nozzle + hot filament beam
    d.polygon([P(hx - 2.6, -8.0), P(hx + 2.6, -8.0), P(hx, -3.2)], fill=AMBER + (255,))
    d.line([*P(hx, -3.2), *P(hx, 7.0)], fill=(255, 120, 60, 220), width=lw(1.0))

    # Printed part on build plate
    d.polygon(
        [P(-12, 14), P(-12, 7), P(-4, 3), P(5, 5), P(11, 9), P(11, 14)],
        fill=(0, 215, 255, 115),
        outline=cy_a,
    )
    # Build plate
    d.polygon(
        [P(-17, 14), P(17, 14), P(19.5, 19.5), P(-19.5, 19.5)],
        fill=(38, 48, 72, 255),
        outline=(150, 175, 215, 255),
    )
    d.line([*P(-17, 14), *P(17, 14)], fill=AMBER + (235,), width=lw(1.2))

    # Glowing network nodes around the ring
    nodes = [
        (-37, -27, cy_a),
        (37, -27, mg_a),
        (38, 25, gr_a),
        (-38, 25, cy_a),
        (0, -46, gr_a),
        (0, 46, mg_a),
    ]
    for i, (nx, ny, col) in enumerate(nodes):
        pulse = 1.0 + 0.22 * math.sin(phase * math.tau + i * 1.1)
        nr = 3.2 * pulse
        d.ellipse([*P(nx - nr - 1.5, ny - nr - 1.5), *P(nx + nr + 1.5, ny + nr + 1.5)],
                  outline=col[:3] + (90,), width=lw(0.8))
        d.ellipse([*P(nx - nr, ny - nr), *P(nx + nr, ny + nr)],
                  fill=(10, 14, 26, 255), outline=col, width=lw(1.5))

    resized = layer.resize((w, h), Image.LANCZOS)
    if base.mode == "RGBA":
        base.alpha_composite(resized)
    else:
        base.paste(resized, (0, 0), resized)


def make_app_icon(size: int) -> Image.Image:
    """Render a square cyber icon (256 or 90) with no text."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = max(2, size // 32)
    rad = max(14, int(size * 0.22))
    d.rounded_rectangle(
        (pad, pad, size - pad - 1, size - pad - 1),
        radius=rad,
        fill=(11, 15, 28, 255),
        outline=(0, 215, 240, 235),
        width=max(2, size // 42),
    )
    # Subtle cyber grid inside
    step = max(10, size // 12)
    for g in range(pad + step, size - pad, step):
        d.line((g, pad + rad // 2, g, size - pad - rad // 2), fill=(25, 36, 58, 95), width=1)
        d.line((pad + rad // 2, g, size - pad - rad // 2, g), fill=(25, 36, 58, 95), width=1)
    draw_bamboo_emblem(img, size / 2.0, size / 2.0, size * 0.80, phase=0.14, small=(size <= 96))
    return img
