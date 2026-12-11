"""Theme, fonts and Arabic-aware text drawing for the simulator.

Pillow here is built with libraqm, so HarfBuzz shapes and reorders Arabic for
us when we pass direction="rtl". We rely on that instead of hand-rolling
arabic-reshaper + bidi, which double-reverses with raqm present.
"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw, ImageFont

from aphone.textutil import rtl_kwargs

FONT_DIRS = [
    "/usr/share/fonts/truetype/noto",
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/liberation",
    "C:/Windows/Fonts",
    "/System/Library/Fonts",
    "/Library/Fonts",
]

BG = "#EFEAE3"
HEADER = "#008069"
BUBBLE_OUT = "#D9FDD3"
BUBBLE_IN = "#FFFFFF"
TEXT = "#111B21"
TEXT_DIM = "#667781"
DIVIDER = "#E9EDEF"
ACCENT = "#25D366"

_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    key = (name, size)
    if key in _CACHE:
        return _CACHE[key]
    for d in FONT_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            f = ImageFont.truetype(p, size)
            _CACHE[key] = f
            return f
    f = ImageFont.load_default()
    _CACHE[key] = f
    return f


AR = "NotoSansArabic-Regular.ttf"
AR_BOLD = "NotoSansArabic-Bold.ttf"
AR_MED = "NotoSansArabic-Medium.ttf"
LATIN = "DejaVuSans.ttf"
LATIN_BOLD = "DejaVuSans-Bold.ttf"


def is_rtl(s: str) -> bool:
    return any("\u0600" <= ch <= "\u06FF" for ch in s)


def _kw(s: str) -> dict:
    # raqm is not in every Pillow wheel (the Windows one lacks it); asking the
    # helper keeps a missing library from killing a render.
    return rtl_kwargs(s)


def measure(draw: ImageDraw.ImageDraw, s: str, f: ImageFont.FreeTypeFont) -> tuple[int, int]:
    if not s:
        return (0, 0)
    box = draw.textbbox((0, 0), s, font=f, **_kw(s))
    return (box[2] - box[0], box[3] - box[1])


def text(draw, xy, s, f, fill=TEXT, align="left", anchor_v="la"):
    """Draw text with native RTL shaping. align is relative to xy[0]."""
    if not s:
        return (0, 0)
    box = draw.textbbox((0, 0), s, font=f, **_kw(s))
    w = box[2] - box[0]
    x = xy[0]
    if align == "right":
        x = xy[0] - w
    elif align == "center":
        x = xy[0] - w // 2
    draw.text((x, xy[1]), s, font=f, fill=fill, **_kw(s))
    return (w, box[3] - box[1])


def wrap(draw, s: str, f: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    words = s.split(" ")
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = (cur + " " + w).strip()
        if measure(draw, trial, f)[0] <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def rrect(draw, box, r, fill=None, outline=None, width=1):
    draw.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)


def circle(draw, cx, cy, r, fill=None, outline=None, width=1):
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill, outline=outline, width=width)


def gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    """Vertical gradient without per-line drawing (draw.line skips zero-height)."""
    w, h = size
    col = Image.new("RGB", (1, h))
    px = col.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = (
            int(top[0] + (bottom[0] - top[0]) * t),
            int(top[1] + (bottom[1] - top[1]) * t),
            int(top[2] + (bottom[2] - top[2]) * t),
        )
    return col.resize((w, h), Image.BILINEAR)


def split_runs(s: str) -> list[tuple[bool, str]]:
    """Split a string into Arabic and non-Arabic runs."""
    runs: list[tuple[bool, str]] = []
    cur, cur_ar = "", None
    for ch in s:
        ar = "\u0600" <= ch <= "\u06FF"
        if cur and ar != cur_ar:
            runs.append((bool(cur_ar), cur))
            cur = ""
        cur += ch
        cur_ar = ar
    if cur:
        runs.append((bool(cur_ar), cur))
    return runs


def mixed_text(draw, xy, s: str, size: int, bold: bool = False, fill: str = TEXT,
               align: str = "left", max_w: int | None = None):
    """Draw Arabic + Latin in one string, each run with a font that has the glyphs."""
    if not s:
        return 0
    if max_w:
        s = s
    runs = split_runs(s)
    parts = []
    for ar, txt in runs:
        f = font(AR_BOLD if bold else AR, size) if ar else font(LATIN_BOLD if bold else LATIN, size)
        kw = rtl_kwargs(txt) if ar else {}
        bb = draw.textbbox((0, 0), txt, font=f, **kw)
        parts.append((ar, txt, f, kw, bb[2] - bb[0]))
    total = sum(p[4] for p in parts)
    x = xy[0]
    if align == "right":
        x = xy[0] - total
    elif align == "center":
        x = xy[0] - total // 2
    rtl_lead = bool(runs and runs[0][0])
    if rtl_lead:
        cx = x + total
        for ar, txt, f, kw, w in parts:
            draw.text((cx - w, xy[1]), txt, font=f, fill=fill, **kw)
            cx -= w
    else:
        cx = x
        for ar, txt, f, kw, w in parts:
            draw.text((cx, xy[1]), txt, font=f, fill=fill, **kw)
            cx += w
    return total


def wrap_mixed(draw, s: str, size: int, bold: bool, max_w: int) -> list[str]:
    words = s.split(" ")
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        runs = split_runs(trial)
        width = 0
        for ar, txt in runs:
            f = font(AR_BOLD if bold else AR, size) if ar else font(LATIN_BOLD if bold else LATIN, size)
            kw = rtl_kwargs(txt) if ar else {}
            bb = draw.textbbox((0, 0), txt, font=f, **kw)
            width += bb[2] - bb[0]
        if width <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines
