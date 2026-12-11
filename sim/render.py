"""Draw a node tree to a realistic phone screenshot.

The simulator's node tree *is* the accessibility tree, so what you see on the
PNG and what the model reads in text are the same objects. That is the point:
the renderer can never disagree with the screen reader.
"""
from __future__ import annotations

import math

from aphone.textutil import rtl_kwargs

from PIL import Image, ImageDraw

from . import theme as T


def _draw_icon(d: ImageDraw.ImageDraw, name: str, box, color: str, width: int = 5):
    x1, y1, x2, y2 = box
    if x2 <= x1 or y2 <= y1:
        return
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    s = min(x2 - x1, y2 - y1) / 2

    if name == "search":
        r = s * 0.62
        d.ellipse([cx - r - s * 0.15, cy - r - s * 0.15, cx + r - s * 0.15, cy + r - s * 0.15],
                  outline=color, width=width)
        d.line([cx + r * 0.55, cy + r * 0.55, cx + s * 0.95, cy + s * 0.95], fill=color, width=width)
    elif name == "menu":
        for i, dy in enumerate((-s * 0.45, 0, s * 0.45)):
            d.ellipse([cx - 7, cy + dy - 7, cx + 7, cy + dy + 7], fill=color)
    elif name == "back":
        d.line([cx + s * 0.35, cy - s * 0.75, cx - s * 0.4, cy], fill=color, width=width + 1)
        d.line([cx - s * 0.4, cy, cx + s * 0.35, cy + s * 0.75], fill=color, width=width + 1)
    elif name == "send":
        d.polygon([(cx - s * 0.8, cy), (cx + s * 0.85, cy - s * 0.8),
                   (cx + s * 0.85, cy + s * 0.8)], fill=color)
    elif name == "mic":
        d.rounded_rectangle([cx - s * 0.28, cy - s * 0.85, cx + s * 0.28, cy + s * 0.15],
                            radius=int(s * 0.28), outline=color, width=width)
        d.arc([cx - s * 0.6, cy - s * 0.45, cx + s * 0.6, cy + s * 0.45], 0, 180, fill=color, width=width)
        d.line([cx, cy + s * 0.45, cx, cy + s * 0.85], fill=color, width=width)
    elif name == "attach":
        d.arc([cx - s * 0.7, cy - s * 0.7, cx + s * 0.3, cy + s * 0.3], 90, 300, fill=color, width=width)
        d.line([cx - s * 0.25, cy - s * 0.45, cx + s * 0.45, cy + s * 0.25], fill=color, width=width)
        d.line([cx + s * 0.45, cy + s * 0.25, cx + s * 0.75, cy + s * 0.6], fill=color, width=width)
    elif name == "emoji":
        d.ellipse([cx - s * 0.8, cy - s * 0.8, cx + s * 0.8, cy + s * 0.8], outline=color, width=width)
        d.ellipse([cx - s * 0.35, cy - s * 0.3, cx - s * 0.15, cy - s * 0.1], fill=color)
        d.ellipse([cx + s * 0.15, cy - s * 0.3, cx + s * 0.35, cy - s * 0.1], fill=color)
        d.arc([cx - s * 0.4, cy - s * 0.1, cx + s * 0.4, cy + s * 0.5], 20, 160, fill=color, width=width)
    elif name == "camera":
        d.rounded_rectangle([cx - s * 0.85, cy - s * 0.55, cx + s * 0.85, cy + s * 0.65],
                            radius=int(s * 0.2), outline=color, width=width)
        d.ellipse([cx - s * 0.32, cy - s * 0.1, cx + s * 0.32, cy + s * 0.5], outline=color, width=width)
    elif name == "call":
        d.arc([cx - s * 0.8, cy - s * 0.9, cx + s * 0.3, cy + s * 0.2], 100, 260, fill=color, width=width + 2)
        d.arc([cx - s * 0.2, cy + s * 0.1, cx + s * 0.9, cy + s * 0.9], 190, 350, fill=color, width=width + 2)
    elif name == "video":
        d.rounded_rectangle([cx - s * 0.85, cy - s * 0.5, cx + s * 0.35, cy + s * 0.5],
                            radius=int(s * 0.2), outline=color, width=width)
        d.polygon([(cx + s * 0.4, cy), (cx + s * 0.9, cy - s * 0.45),
                   (cx + s * 0.9, cy + s * 0.45)], outline=color, fill=color)
    elif name == "plus":
        d.line([cx - s * 0.7, cy, cx + s * 0.7, cy], fill=color, width=width + 2)
        d.line([cx, cy - s * 0.7, cx, cy + s * 0.7], fill=color, width=width + 2)
    elif name == "check":
        d.line([cx - s * 0.6, cy, cx - s * 0.1, cy + s * 0.5], fill=color, width=width + 1)
        d.line([cx - s * 0.1, cy + s * 0.5, cx + s * 0.65, cy - s * 0.5], fill=color, width=width + 1)
    elif name == "doublecheck":
        for off in (-s * 0.35, s * 0.05):
            d.line([cx - s * 0.6 + off, cy, cx - s * 0.15 + off, cy + s * 0.42], fill=color, width=width)
            d.line([cx - s * 0.15 + off, cy + s * 0.42, cx + s * 0.6 + off, cy - s * 0.42], fill=color, width=width)
    elif name == "wifi":
        for i, r in enumerate((0.35, 0.62, 0.9)):
            d.arc([cx - s * r, cy - s * r * 0.9, cx + s * r, cy + s * r * 0.9], 215, 325, fill=color, width=width - 1)
        d.ellipse([cx - 5, cy + s * 0.35, cx + 5, cy + s * 0.55], fill=color)
    elif name == "battery":
        d.rounded_rectangle([cx - s * 0.9, cy - s * 0.4, cx + s * 0.6, cy + s * 0.4],
                            radius=5, outline=color, width=3)
        d.rectangle([cx + s * 0.6, cy - s * 0.15, cx + s * 0.78, cy + s * 0.15], fill=color)
        d.rectangle([cx - s * 0.78, cy - s * 0.28, cx + s * 0.25, cy + s * 0.28], fill=color)
    elif name == "signal":
        for i in range(4):
            h = s * (0.3 + i * 0.22)
            d.rectangle([cx - s * 0.85 + i * s * 0.45, cy + s * 0.45 - h,
                         cx - s * 0.55 + i * s * 0.45, cy + s * 0.45], fill=color)
    elif name == "clock":
        d.ellipse([cx - s * 0.85, cy - s * 0.85, cx + s * 0.85, cy + s * 0.85], outline=color, width=width)
        d.line([cx, cy, cx, cy - s * 0.5], fill=color, width=width)
        d.line([cx, cy, cx + s * 0.4, cy], fill=color, width=width)
    elif name == "chat":
        d.rounded_rectangle([cx - s * 0.8, cy - s * 0.6, cx + s * 0.8, cy + s * 0.55],
                            radius=int(s * 0.2), outline=color, width=width)
        d.polygon([(cx - s * 0.3, cy + s * 0.55), (cx - s * 0.3, cy + s * 0.9), (cx + s * 0.05, cy + s * 0.55)],
                  fill=color)
    elif name == "tabs":
        d.rectangle([cx - s * 0.8, cy - s * 0.6, cx + s * 0.8, cy + s * 0.6], outline=color, width=width)


def render(tree: dict, size: tuple[int, int] = (1080, 2400)) -> Image.Image:
    img = Image.new("RGB", size, "#ffffff")
    d = ImageDraw.Draw(img)
    _draw_node(img, d, tree)
    return img


def _draw_node(img: Image.Image, d: ImageDraw.ImageDraw, node: dict) -> None:
    st = node.get("style") or {}
    kind = st.get("kind", "none")
    box = node.get("bounds") or [0, 0, 0, 0]
    x1, y1, x2, y2 = box

    if kind == "wallpaper":
        img.paste(T.gradient((x2 - x1, y2 - y1), (14, 36, 52), (36, 86, 116)), (x1, y1))
    elif kind == "fill":
        T.rrect(d, box, st.get("radius", 0), fill=st.get("fill"), outline=st.get("outline"),
                width=st.get("width", 1))
    elif kind == "dim":
        shade = Image.new("RGB", (x2 - x1, y2 - y1), (0, 0, 0))
        img.paste(Image.blend(img.crop((x1, y1, x2, y2)), shade, st.get("alpha", 0.55)), (x1, y1))
    elif kind == "appbar":
        d.rectangle(box, fill=st.get("fill", T.HEADER))
    elif kind == "statusbar":
        d.rectangle(box, fill=st.get("fill", "#00000000"))
        _status_bar(d, box, st)
    elif kind == "text":
        _text_node(d, node, st)
    elif kind == "icon":
        _draw_icon(d, st.get("icon", "plus"), box, st.get("color", T.TEXT), st.get("width", 5))
    elif kind == "avatar":
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        r = (x2 - x1) // 2
        T.circle(d, cx, cy, r, fill=st.get("fill", "#8FA6B2"))
        f = T.font(T.AR_BOLD, int(r * 0.9))
        letter = st.get("initial", "؟")
        bb = d.textbbox((0, 0), letter, font=f, **rtl_kwargs(letter))
        d.text((cx - (bb[0] + bb[2]) / 2, cy - (bb[1] + bb[3]) / 2), letter, font=f,
               fill="#ffffff", **rtl_kwargs(letter))
    elif kind == "bubble":
        _bubble(d, node, st)
    elif kind == "fab":
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        r = (x2 - x1) // 2
        d.ellipse([cx - r, cy - r + 3, cx + r, cy + r + 3], fill="#00000022")
        T.circle(d, cx, cy, r, fill=st.get("fill", T.ACCENT))
        _draw_icon(d, st.get("icon", "plus"), [cx - r * 0.45, cy - r * 0.45, cx + r * 0.45, cy + r * 0.45],
                   st.get("color", "#ffffff"), 5)
    elif kind == "keyboard":
        _keyboard(d, box, st)
    elif kind == "badge":
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        r = min(x2 - x1, y2 - y1) // 2
        T.circle(d, cx, cy, r, fill=st.get("fill", T.ACCENT))
        f = T.font(T.LATIN_BOLD, int(r * 1.1))
        T.text(d, (cx, cy - int(r * 0.62)), st.get("label", ""), f, fill="#ffffff", align="center")
    elif kind == "nav":
        d.rectangle(box, fill=st.get("fill", "#000000"))
        cy = (y1 + y2) // 2
        for i, cx in enumerate((x1 + 170, x1 + 540, x1 + 910)):
            if i == 0:
                d.line([cx - 34, cy, cx + 34, cy], fill="#ffffff", width=6)
            elif i == 1:
                T.circle(d, cx, cy, 26, outline="#ffffff", width=6)
            else:
                d.polygon([(cx - 30, cy + 22), (cx, cy - 22), (cx + 30, cy + 22)], outline="#ffffff", fill=None)
    elif kind == "divider":
        d.line([x1, y1, x2, y1], fill=st.get("fill", T.DIVIDER), width=st.get("width", 2))

    for child in node.get("children", []):
        _draw_node(img, d, child)


def _text_node(d, node, st):
    x1, y1, x2, y2 = node["bounds"]
    s = node.get("text") or st.get("label") or ""
    if not s:
        return
    size = st.get("size", 44)
    bold = st.get("bold", False)
    fam = st.get("font") or (T.AR_BOLD if bold else T.AR)
    if st.get("latin"):
        fam = T.LATIN_BOLD if bold else T.LATIN
    f = T.font(fam, size)
    align = st.get("align", "right")
    color = st.get("color", T.TEXT)
    h = T.measure(d, s, f)[1]
    ty = y1 + (y2 - y1 - h) // 2 - int(size * 0.22)
    if align == "right":
        tx = x2 - st.get("pad", 0)
    elif align == "center":
        tx = (x1 + x2) // 2
    else:
        tx = x1 + st.get("pad", 0)
    if st.get("wrap"):
        lines = T.wrap(d, s, f, x2 - x1)
        for i, ln in enumerate(lines):
            T.text(d, (tx, ty + i * int(size * 1.45)), ln, f, fill=color, align=align)
        return
    T.text(d, (tx, ty), s, f, fill=color, align=align)


def _bubble(d, node, st):
    x1, y1, x2, y2 = node["bounds"]
    out = st.get("out", False)
    T.rrect(d, [x1 + 2, y1 + 3, x2 + 2, y2 + 3], 26, fill="#00000010")
    T.rrect(d, node["bounds"], 26, fill=st.get("fill", T.BUBBLE_OUT if out else T.BUBBLE_IN))
    s = node.get("text") or ""
    f = T.font(T.AR, st.get("size", 42))
    lines = T.wrap(d, s, f, (x2 - x1) - 48)
    lh = int(st.get("size", 42) * 1.42)
    th = len(lines) * lh
    ty = y1 + ((y2 - y1) - th) // 2
    for i, ln in enumerate(lines):
        T.text(d, (x2 - 24, ty + i * lh), ln, f, fill=T.TEXT, align="right")
    # timestamp inside bubble, bottom-left
    ts = st.get("time", "")
    if ts:
        ft = T.font(T.AR, int(st.get("size", 42) * 0.62))
        T.text(d, (x1 + 18, y2 - int(lh * 0.95)), ts, ft, fill=T.TEXT_DIM, align="left")
        _draw_icon(d, "doublecheck" if out else "check", [x1 + 18 + T.measure(d, ts, ft)[0] + 6,
                                                          y2 - int(lh * 0.95), x1 + 44 + T.measure(d, ts, ft)[0],
                                                          y2 - int(lh * 0.5)],
                   T.ACCENT if out else T.TEXT_DIM, 3)


def _status_bar(d, box, st):
    x1, y1, x2, y2 = box
    fg = st.get("color", "#ffffff")
    f = T.font(T.LATIN_BOLD, 34)
    d.text((x1 + 40, y1 + 18), st.get("time", "9:41"), font=f, fill=fg)
    _draw_icon(d, "battery", [x2 - 90, y1 + 14, x2 - 40, y2 - 14], fg, 3)
    _draw_icon(d, "wifi", [x2 - 165, y1 + 12, x2 - 115, y2 - 12], fg, 3)
    _draw_icon(d, "signal", [x2 - 250, y1 + 14, x2 - 195, y2 - 14], fg, 3)


def _keyboard(d, box, st):
    x1, y1, x2, y2 = box
    d.rectangle(box, fill="#D1D5DB")
    rows = [
        "ض ص ث ق ف غ ع ه خ ح ج د",
        "ش س ي ب ل ا ت ن م ك ط",
        "ئ ء ؤ ر لا ى ة و ز ظ",
    ]
    key_w = 78
    gap = 6
    ky = y2 - (3 * 124 + 130 + 14)
    f = T.font(T.AR_MED, 44)
    for r, row in enumerate(rows):
        keys = row.split(" ")
        total = len(keys) * key_w + (len(keys) - 1) * gap
        sx = x1 + (x2 - x1 - total) // 2
        for i, k in enumerate(keys):
            kx = sx + i * (key_w + gap)
            d.rounded_rectangle([kx, ky, kx + key_w, ky + 110], radius=12, fill="#FFFFFF")
            T.text(d, (kx + key_w // 2, ky + 26), k, f, fill=T.TEXT, align="center")
        ky += 110 + 14
    # bottom row
    d.rounded_rectangle([x1 + 24, ky, x1 + 190, ky + 110], radius=12, fill="#ABB0B6")
    T.text(d, (x1 + 107, ky + 30), "?123", T.font(T.LATIN, 34), fill=T.TEXT, align="center")
    d.rounded_rectangle([x1 + 205, ky, x2 - 205, ky + 110], radius=12, fill="#FFFFFF")
    T.text(d, ((x1 + 205 + x2 - 205) // 2, ky + 26), st.get("space", "مسافة"), f, fill=T.TEXT, align="center")
    d.rounded_rectangle([x2 - 190, ky, x2 - 24, ky + 110], radius=12, fill="#ABB0B6")
    T.text(d, (x2 - 107, ky + 30), "⌫", T.font(T.LATIN, 40), fill=T.TEXT, align="center")
