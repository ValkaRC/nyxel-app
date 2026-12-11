"""Turn a trace into annotated frames: what the model saw, chose, and where it tapped.

Three kinds of step are kept visually separate:
  blue  - the model's own choice from the shortlist
  amber - an answer that was refused and re-planned
  green - the completion check that agreed the task was done
Every frame carries a SIMULATED DEVICE badge because that is what ran.
"""
from __future__ import annotations

import json
import os

from PIL import Image, ImageDraw

from sim import theme as T

W, H = 1920, 1080
PH_X, PH_Y, PH_W, PH_H = 56, 110, 460, 858
PX = 548
PR = W - 44

INK = "#0E1116"
PANEL = "#151C25"
LINE = "#232C38"
MUTED = "#8A97A6"
DIM = "#5E6B7A"
WHITE = "#F2F5F8"
BLUE = "#4C9AFF"
AMBER = "#FFB020"
GREEN = "#2ECC71"
RED = "#FF453A"


def _bg() -> Image.Image:
    img = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=(int(11 + 7 * t), int(15 + 9 * t), int(21 + 13 * t)))
    return img


def _plain(line: str) -> str:
    """Tree lines read better without the quote marks around labels."""
    return line.replace('"', "").replace("  ", " · ", 1)


def _badge(d, xy, text, fg, bg, size=18):
    w = T.mixed_text(d, (0, -200), text, size, bold=True, fill=fg)  # measure offscreen
    x, y = xy
    d.rounded_rectangle((x, y, x + w + 26, y + size + 16), radius=7, fill=bg)
    T.mixed_text(d, (x + 13, y + 7), text, size, bold=True, fill=fg)
    return w + 26


def _box(d, y, h, title=None, title_col=DIM):
    d.rounded_rectangle((PX, y, PR, y + h), radius=12, fill=PANEL, outline=LINE, width=1)
    if title:
        T.mixed_text(d, (PX + 18, y + 10), title, 15, bold=True, fill=title_col)
    return y + h


def annotate(step: dict, task: str, message: str, total: int, meta: dict) -> Image.Image:
    img = _bg()
    d = ImageDraw.Draw(img)
    act = step["action"]
    name = act["name"]
    src = act.get("source", "model")

    # ---------------------------------------------------------------- header
    T.mixed_text(d, (W - 40, 22), task, 32, bold=True, fill=WHITE, align="right")
    if message:
        T.mixed_text(d, (W - 40, 64), message, 22, fill=MUTED, align="right")
    _badge(d, (40, 30), "OFFLINE · LOCAL MODEL", GREEN, "#10241A")
    d.line([(0, 104), (W, 104)], fill=LINE, width=1)

    # ----------------------------------------------------------------- phone
    shot = Image.open(step["screenshot"]).convert("RGB")
    # fit any aspect: portrait phone or landscape desktop window
    scale = min(PH_W / shot.width, PH_H / shot.height)
    phone = shot.resize((int(shot.width * scale), int(shot.height * scale)), Image.LANCZOS)
    ox = PH_X + (PH_W - phone.width) // 2
    oy = PH_Y + (PH_H - phone.height) // 2
    img.paste(phone, (ox, oy))
    d.rectangle((ox - 2, oy - 2, ox + phone.width + 1, oy + phone.height + 1), outline="#2B3542", width=3)

    tb, xy = step.get("target_bounds"), step.get("resolved_xy")
    if tb:
        x1 = ox + tb["x1"] * scale
        y1 = oy + tb["y1"] * scale
        x2 = ox + tb["x2"] * scale
        y2 = oy + tb["y2"] * scale
        d.rounded_rectangle((x1 - 5, y1 - 5, x2 + 5, y2 + 5), radius=10, outline=RED, width=5)
        for cx, cy, dx, dy in ((x1 - 5, y1 - 5, 1, 1), (x2 + 5, y1 - 5, -1, 1),
                               (x1 - 5, y2 + 5, 1, -1), (x2 + 5, y2 + 5, -1, -1)):
            d.line([(cx, cy), (cx + 20 * dx, cy)], fill=RED, width=5)
            d.line([(cx, cy), (cx, cy + 20 * dy)], fill=RED, width=5)
    if xy:
        px, py = ox + xy[0] * scale, oy + xy[1] * scale
        for r, a in ((30, 55), (19, 105), (10, 190)):
            dot = Image.new("RGB", (r * 2, r * 2), (255, 69, 58))
            mask = Image.new("L", (r * 2, r * 2), 0)
            ImageDraw.Draw(mask).ellipse([0, 0, r * 2 - 1, r * 2 - 1], fill=a)
            img.paste(dot, (int(px - r), int(py - r)), mask)
        d = ImageDraw.Draw(img)
        d.line([(px - 10, py), (px + 10, py)], fill="#ffffff", width=3)
        d.line([(px, py - 10), (px, py + 10)], fill="#ffffff", width=3)

    d.rounded_rectangle((PH_X + 6, PH_Y + PH_H - 42, PH_X + 214, PH_Y + PH_H - 8), radius=7, fill="#0B0F14")
    T.mixed_text(d, (PH_X + 18, PH_Y + PH_H - 36), meta.get("device_label", "SIMULATED DEVICE"),
                 17, bold=True, fill=AMBER)

    # ----------------------------------------------------------------- panel
    if name == "done":
        kind, colour, blurb = "COMPLETION CHECK", GREEN, "the model stopped, and the checker agreed"
    elif src != "model":
        kind, colour, blurb = "REPAIRED", AMBER, "the first answer was refused, so it re-planned"
    else:
        kind, colour, blurb = "MODEL DECISION", BLUE, "picked from the accessibility tree"

    y = 128
    T.mixed_text(d, (PX, y), f"STEP {step['step']:02d} / {total:02d}", 26, bold=True, fill=DIM)
    _badge(d, (PX + 210, y - 4), kind, "#0B0F14", colour)

    y = 176
    label = (act.get("label") or name).replace('"', "")
    T.mixed_text(d, (PX, y), label, 36, bold=True, fill=WHITE)
    y = 232
    T.mixed_text(d, (PX, y), blurb, 21, fill=MUTED)

    # thought
    y = 268
    thought = act.get("reason") or "(no reasoning returned)"
    lines = T.wrap_mixed(d, thought, 23, False, PR - PX - 40)[:3]
    _box(d, y, 62 + 30 * len(lines), "MODEL THOUGHT")
    for i, ln in enumerate(lines):
        T.mixed_text(d, (PR - 18, y + 36 + i * 30), ln, 23, fill="#D8E0E8", align="right")

    # facts
    y += 62 + 30 * len(lines) + 22
    facts = [("DECISION TIME", f"{step.get('elapsed_s', 0):.1f} s"),
             ("NODES READ", str(step.get("screen_elements", 0)))]
    if xy:
        facts.insert(0, ("TAPPED AT", f"x={xy[0]}  y={xy[1]}"))
    if name == "type":
        facts.insert(0, ("TYPED", f"{len(act.get('text') or '')} Arabic chars"))
    colw = (PR - PX) // 2
    for i, (k, v) in enumerate(facts[:4]):
        cx = PX + (i % 2) * colw
        cy = y + (i // 2) * 62
        T.mixed_text(d, (cx, cy), k, 15, bold=True, fill=DIM)
        T.mixed_text(d, (cx, cy + 22), v, 24, fill=WHITE)
    y += 62 * ((len(facts[:4]) + 1) // 2) + 14

    # screen as text
    stext = step.get("screen_text") or ""
    slines = [ln for ln in stext.split("\n") if ln.strip()][:7]
    box_h = 46 + 26 * max(1, len(slines))
    _box(d, y, box_h, "SCREEN AS TEXT  ·  NOT A SCREENSHOT")
    for i, ln in enumerate(slines):
        T.mixed_text(d, (PX + 18, y + 34 + i * 26), _plain(ln)[:96], 19, fill="#9FB3C8")
    y += box_h + 16

    if step.get("note"):
        _box(d, y, 52)
        T.mixed_text(d, (PR - 18, y + 16), step["note"][:110], 20, fill="#9FB3C8", align="right")
        y += 66

    # trajectory rail
    rail_y = H - 128
    T.mixed_text(d, (PX, rail_y - 30), "TRAJECTORY", 15, bold=True, fill=DIM)
    for i in range(total):
        bx = PX + i * 66
        col = colour if i + 1 == step["step"] else ("#3A4756" if i + 1 < step["step"] else "#1C242E")
        d.rounded_rectangle((bx, rail_y, bx + 52, rail_y + 11), radius=5, fill=col)

    # footer
    d.line([(0, H - 92), (W, H - 92)], fill=LINE, width=1)
    foot = f"{meta['model']} · {meta['quant']} · {meta['threads']} CPU thread · {meta['toks_per_s']} tok/s · no network, no API"
    T.mixed_text(d, (40, H - 74), foot, 19, fill="#66737F")
    T.mixed_text(d, (W - 40, H - 74), "screen read as a text tree, not pixels", 19, fill="#66737F", align="right")
    return img


def build_frames(trace_path: str, out_dir: str, meta: dict) -> list[str]:
    with open(trace_path, encoding="utf-8") as fh:
        trace = json.load(fh)
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    steps = trace["steps"]
    for step in steps:
        img = annotate(step, trace["task"], trace.get("message", ""), len(steps), meta)
        p = os.path.join(out_dir, f"ann_{step['step']:02d}.png")
        img.save(p)
        paths.append(p)
    return paths
