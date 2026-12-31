"""CD-rack main menu (left expanded card + uniform slanted cases) for 320x170 LCD."""

from __future__ import annotations

import time
from typing import Any

from PIL import Image, ImageDraw

from . import __version__, i18n
from .logo import draw_bamboo_emblem

BG = (9, 12, 21)
HDR = (14, 18, 29)
LINE = (34, 42, 62)
TEXT = (241, 245, 249)
MUTED = (164, 176, 196)
DIM = (100, 116, 139)

HOME_COLOR = (52, 211, 153)   # Emerald bamboo
CARD_DEFS = [
    ("home", HOME_COLOR, "01"),
    ("overview", (56, 189, 248), "02"),
    ("add", (52, 211, 153), "03"),
    ("alerts", (245, 158, 11), "04"),
    ("settings", (167, 139, 250), "05"),
]


def mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(round(a[0] * (1 - t) + b[0] * t)),
        int(round(a[1] * (1 - t) + b[1] * t)),
        int(round(a[2] * (1 - t) + b[2] * t)),
    )


def _draw_slanted_case(
    img: Image.Image,
    x_front: int,
    y_top: int,
    h: int,
    depth_w: int,
    slant_y: int,
    accent: tuple[int, int, int],
    label: str,
    badge: str,
    font_fn,
    dim: float = 0.0,
) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    spine_w = 5
    col = mix(accent, BG, dim)
    p_tl = (x_front, y_top)
    p_bl = (x_front, y_top + h)
    p_tr = (x_front + spine_w + depth_w, y_top + slant_y)
    p_br = (x_front + spine_w + depth_w, y_top + h - slant_y)
    d.polygon(
        [p_tl, (x_front + spine_w, y_top), (x_front + spine_w, y_top + h), p_bl],
        fill=mix(col, (0, 0, 0), 0.45) + (255,),
    )
    d.polygon(
        [(x_front + spine_w, y_top), p_tr, p_br, (x_front + spine_w, y_top + h)],
        fill=mix((24, 30, 46), col, 0.18) + (255,),
        outline=col + (255,),
    )
    d.line([(x_front + spine_w, y_top), (x_front + spine_w, y_top + h)], fill=col + (255,), width=1)
    fx = x_front + spine_w + depth_w / 2.0 + 1
    f_lab = font_fn(10)
    f_bdg = font_fn(8)
    if all(ord(ch) < 128 for ch in label):
        # Short English label horizontally centered
        d.text((fx, y_top + h / 2.0), label[:4], font=f_bdg, fill=mix(TEXT, BG, dim), anchor="mm")
    else:
        chars = list(label)
        total = len(chars) * 13
        yy = y_top + h / 2.0 - total / 2.0 + 6
        for ch in chars:
            d.text((fx, yy), ch, font=f_lab, fill=mix(TEXT, BG, dim), anchor="mm")
            yy += 13
    d.text((fx, y_top + h - slant_y - 9), badge, font=f_bdg, fill=mix(col, TEXT, 0.25), anchor="mm")


def render_card_menu(
    img: Image.Image,
    idx: int,
    lang: str,
    stats: dict[str, Any],
    font_fn,
    phase: float | None = None,
    ip_str: str = "",
    toast: str = "",
) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    sid, accent, _ = CARD_DEFS[idx % len(CARD_DEFS)]
    if phase is None:
        phase = (time.monotonic() * 0.18) % 1.0

    # Header
    d.rectangle((0, 0, 319, 18), fill=HDR)
    d.line((0, 18, 319, 18), fill=LINE)
    brand = i18n.t("brand", lang)
    f12 = font_fn(12)
    f10 = font_fn(10)
    f9 = font_fn(9)
    d.text((6, 9), brand, font=f12, fill=(240, 244, 255), anchor="lm")
    bx = 6 + int(d.textlength(brand, font=f12)) + 6
    tag = i18n.t("home_tag" if sid == "home" else f"menu_{sid}", lang)
    tw = int(d.textlength(tag, font=f10)) + 10
    d.rounded_rectangle((bx, 3, bx + tw, 16), radius=4, fill=mix(HDR, accent, 0.25), outline=accent)
    d.text((bx + 5, 9.5), tag, font=f10, fill=accent, anchor="lm")

    pos = f"{idx + 1:02d}/{len(CARD_DEFS):02d}"
    d.text((314, 9), pos, font=f10, fill=(210, 220, 240), anchor="rm")
    if ip_str:
        rx = 314 - int(d.textlength(pos, font=f10)) - 6
        if rx - (bx + tw) > 48:
            d.text((rx, 9), ip_str, font=f9, fill=(138, 152, 180), anchor="rm")

    # Right slanted cases (4 remaining cards)
    xs = [194, 224, 254, 284]
    dims = [0.04, 0.15, 0.26, 0.38]
    n = len(CARD_DEFS)
    for k in range(len(xs) - 1, -1, -1):
        ci = (idx + 1 + k) % n
        csid, cacc, cbdg = CARD_DEFS[ci]
        clab = i18n.t(f"rack_{csid}", lang)
        _draw_slanted_case(img, xs[k], 24, 121, 21, 8, cacc, clab, cbdg, font_fn, dim=dims[k])

    # Left expanded card
    d = ImageDraw.Draw(img, "RGBA")
    x0, y0, x1, y1 = 10, 24, 186, 145
    d.rounded_rectangle([x0 - 1, y0 + 2, x1 + 3, y1 + 4], radius=10, fill=(0, 0, 0, 120))
    d.rounded_rectangle([x0, y0, x1, y1], radius=9, fill=(22, 28, 44, 255), outline=accent + (255,), width=2)
    d.rounded_rectangle([x0 + 2, y0 + 2, x1 - 2, y0 + 7], radius=3, fill=accent + (220,))

    # Card tag
    ctw = int(d.textlength(tag, font=f10)) + 12
    d.rounded_rectangle([x0 + 8, y0 + 12, x0 + 8 + ctw, y0 + 26], radius=4,
                        fill=mix((22, 28, 44), accent, 0.25) + (255,))
    d.text((x0 + 14, y0 + 19), tag, font=f10, fill=accent, anchor="lm")

    total = stats.get("total", 0)
    printing = stats.get("printing", 0)
    errors = stats.get("errors", 0)
    alerts_n = stats.get("alerts", 0)

    if sid == "home":
        # 中/EN pill
        d.rounded_rectangle([x1 - 44, y0 + 12, x1 - 8, y0 + 26], radius=6,
                            fill=(14, 18, 30, 255), outline=(70, 84, 112, 255))
        if lang == "zh":
            d.rounded_rectangle([x1 - 43, y0 + 13, x1 - 27, y0 + 25], radius=5, fill=accent + (255,))
            d.text((x1 - 35, y0 + 19), "中", font=f9, fill=(10, 14, 20), anchor="mm")
            d.text((x1 - 17, y0 + 19), "EN", font=f9, fill=MUTED, anchor="mm")
        else:
            d.rounded_rectangle([x1 - 26, y0 + 13, x1 - 9, y0 + 25], radius=5, fill=accent + (255,))
            d.text((x1 - 35, y0 + 19), "中", font=f9, fill=MUTED, anchor="mm")
            d.text((x1 - 17, y0 + 19), "EN", font=f9, fill=(10, 14, 20), anchor="mm")

        draw_bamboo_emblem(img, x1 - 40, y0 + 75, 76, phase=phase)
        d = ImageDraw.Draw(img, "RGBA")
        tx = x0 + 7
        d.text((tx, y0 + 30), "Z0_Bamboo", font=f12, fill=(246, 248, 255))
        sub = i18n.t("subtitle", lang)
        lines = [
            (sub, MUTED, f9),
            (f"v{__version__}", accent, f10),
            (i18n.t("printers_count", lang, n=total), (52, 211, 153), f10),
            (i18n.t("summary_line", lang, printing=printing, err=errors),
             (245, 158, 11) if errors else (56, 189, 248), f9),
            (i18n.t("lang_hint", lang), (56, 189, 248), f9),
        ]
        for i, (txt, col, fn) in enumerate(lines):
            d.text((tx, y0 + 48 + i * 14), txt, font=fn, fill=col)
    else:
        f15 = font_fn(15)
        title = i18n.t(f"menu_{sid}", lang)
        sub = i18n.t(f"menu_{sid}_sub", lang)
        d.text((x0 + 10, y0 + 34), title, font=f15, fill=(246, 248, 255))
        d.text((x0 + 10, y0 + 57), sub, font=f10, fill=MUTED)
        if sid == "overview":
            info = [
                (i18n.t("printers_count", lang, n=total), (56, 189, 248)),
                (i18n.t("summary_line", lang, printing=printing, err=errors),
                 (244, 63, 94) if errors else (52, 211, 153)),
                (i18n.t("readonly_note", lang), DIM),
            ]
        elif sid == "add":
            info = [
                ("SSDP · UDP 2021/1990", (52, 211, 153)),
                ("LAN · MQTT TLS :8883", (56, 189, 248)),
                ("Cloud · bambulab.cn / .com", (167, 139, 250)),
            ]
        elif sid == "alerts":
            info = [
                (f"{alerts_n} " + ("条记录" if lang == "zh" else "records"), (245, 158, 11)),
                ("完成 · 失败 · HMS" if lang == "zh" else "Finish · Fail · HMS", MUTED),
            ]
        else:
            cloud_st = stats.get("cloud_email") or i18n.t("set_not_logged", lang)
            info = [
                (f"{i18n.t('set_lang', lang)}: {'中文' if lang == 'zh' else 'English'}", (167, 139, 250)),
                (f"Cloud: {cloud_st[:18]}", MUTED),
            ]
        yy = y0 + 78
        for txt, col in info:
            d.text((x0 + 10, yy), txt, font=f9, fill=col)
            yy += 14

    # Footer
    if toast:
        tw = int(d.textlength(toast, font=f10))
        tx0 = max(6, (320 - tw - 20) // 2)
        d.rounded_rectangle((tx0, 153, tx0 + tw + 20, 168), radius=5,
                            fill=mix((11, 14, 22), accent, 0.2), outline=accent)
        d.text((160, 160.5), toast, font=f10, fill=TEXT, anchor="mm")
    else:
        dx = 8
        for i, (_, cacc, _) in enumerate(CARD_DEFS):
            if i == idx:
                d.rounded_rectangle((dx, 159, dx + 10, 163), radius=2, fill=cacc)
                dx += 13
            else:
                d.ellipse((dx, 160, dx + 3, 163), fill=mix((25, 30, 44), cacc, 0.5))
                dx += 6
        hint = i18n.t("rack_hint_home" if sid == "home" else "rack_hint_card", lang)
        d.text((315, 161), hint, font=f9, fill=(145, 158, 185), anchor="rm")
