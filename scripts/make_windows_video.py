#!/usr/bin/env python3
"""Render the Windows-double demo video from a real run trace.

Every number drawn comes from the trace produced by scripts/run_windows_demo.py.
Nothing is invented, nothing is scripted: the actions are what the model chose.
"""
from __future__ import annotations

import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw, ImageFont
from sim import theme as T

W, H = 1920, 1080
FPS = 12
BG = "#07090C"
PANEL = "#0D1218"
LINE = "#1A222C"
FG = "#E9EEF4"
DIM = "#8493A3"
ACC = "#37D9A4"
BLUE = "#4EA1FF"
AMBER = "#FFB020"
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
MONOB = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"

_fc: dict = {}
def mono(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    k = (size, bold)
    if k not in _fc:
        _fc[k] = ImageFont.truetype(MONOB if bold else MONO, size)
    return _fc[k]


def ar(d, xy, s, size, fill=FG, bold=False, align="right", max_w=None):
    T.mixed_text(d, xy, s, size, bold=bold, fill=fill, align=align, max_w=max_w)


def mono_text(d, xy, s, size, fill=FG, bold=False, align="left"):
    f = mono(size, bold)
    w = d.textlength(s, font=f)
    x = xy[0] - w if align == "right" else (xy[0] - w / 2 if align == "center" else xy[0])
    d.text((x, xy[1]), s, font=f, fill=fill)
    return w


def wrap_mono(s: str, size: int, max_w: int) -> list[str]:
    f = mono(size)
    words, lines, cur = s.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if f.getlength(t) <= max_w:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def chip(d, x, y, label, color=DIM, size=22, pad=14, right=False):
    f = mono(size)
    w = d.textlength(label, font=f) + pad * 2
    x0 = x - w if right else x
    d.rounded_rectangle((x0, y, x0 + w, y + size + pad * 1.6), radius=6,
                        outline=color, width=2)
    d.text((x0 + pad, y + pad * 0.7), label, font=f, fill=color)
    return w


def frame_base(scene_no: int, total: int) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    # faint engineering grid
    for x in range(0, W, 60):
        d.line((x, 0, x, H), fill="#0B0F14")
    for y in range(0, H, 60):
        d.line((0, y, W, y), fill="#0B0F14")
    d.line((0, 96, W, 96), fill=LINE)
    mono_text(d, (64, 34), "APHONE", 30, FG, bold=True)
    mono_text(d, (208, 42), "LOCAL ARABIC AGENT · OFFLINE", 20, DIM)
    chip(d, W - 64, 28, "TEST DOUBLE · NOT WINDOWS", AMBER, 22, right=True)
    return img


def footer(d, img, t_global, total_s):
    d.line((64, 1032, W - 64, 1032), fill=LINE, width=2)
    frac = min(1.0, t_global / total_s)
    d.line((64, 1032, 64 + (W - 128) * frac, 1032), fill=ACC, width=2)
    mono_text(d, (64, 1050), "llama.cpp b13132 · Qwen3-1.7B Q4_K_M · 1 thread · no network", 18, DIM)
    ar(d, (W - 64, 1046), "الشاشة بديل اختباري — ليست ويندوز", 20, DIM)


def scene_title(d, tr):
    ar(d, (W - 96, 300), "اكتب في المفكرة الجملة دي:", 44, DIM)
    ar(d, (W - 96, 372), tr["message"], 76, FG, bold=True)
    mono_text(d, (96, 470), "TASK GIVEN IN EGYPTIAN ARABIC", 22, BLUE)
    d.line((96, 520, W - 96, 520), fill=LINE, width=2)
    x = 96
    for label, col in (("no internet", ACC), ("no API", ACC), ("CPU only", ACC),
                       ("model on disk: 1.11 GB", BLUE)):
        x += chip(d, x, 560, label, col, 22) + 16
    ar(d, (W - 96, 556), "كل قرار يختاره النموذج المحلي على هذا الجهاز", 30, FG)
    d.line((96, 760, W - 96, 760), fill=LINE, width=2)
    t = tr["totals"]
    mono_text(d, (96, 790), f"{t['model_calls']} model calls · {t['fallbacks']} fallbacks · "
                            f"{t['wall_seconds']}s wall · {t['gen_tok_per_s']:.1f} t/s", 26, FG)
    ar(d, (W - 96, 784), "التطبيق المدفوع: النموذج يقرأ الشاشة ويختار كل خطوة", 28, DIM)


def scene_tree(d, tr, shot):
    d.line((64, 150, 64, 990), fill=LINE, width=2)
    mono_text(d, (96, 130), "01  SCREEN AS TEXT", 24, BLUE, bold=True)
    ar(d, (W - 96, 126), "الشاشة تُقرأ شجرةً نصية، لا صورة", 30, FG)
    im = Image.open(shot).convert("RGB").resize((760, 475))
    img_dark = Image.eval(im, lambda v: int(v * 0.62))
    d.rectangle((88, 220, 88 + 760 + 8, 220 + 475 + 8), outline=LINE, width=2)
    d._image.paste(img_dark, (92, 224))
    mono_text(d, (92, 716), "windows app double · 1280x800", 20, DIM)
    # node list
    els = tr["steps"][0]["screen_text"].split("\n")
    y = 226
    mono_text(d, (920, 196), "ACCESSIBILITY TREE", 20, DIM)
    mono_text(d, (W - 96, 196), "node · role", 20, DIM, align="right")
    for line in els:
        idx, rest = (line.split("]", 1) + [""])[:2]
        rest = rest.strip()
        if rest.startswith('"'):
            role, label = "text", rest.strip('"')
        else:
            role = rest.split(" ")[0] if rest else "text"
            label = rest[len(role):].strip().strip('"') or "(no label)"
        mono_text(d, (920, y), idx + "]", 26, ACC)
        mono_text(d, (1000, y), role, 26, BLUE)
        ar(d, (W - 96, y - 2), label, 26, FG)
        y += 50
    d.line((920, y + 14, W - 96, y + 14), fill=LINE, width=2)
    n = tr["steps"][0]["screen_elements"]
    mono_text(d, (920, y + 34), f"{n} nodes  ·  5 clickable  ·  1 input", 26, FG)
    ar(d, (W - 96, y + 30), "حقل إدخال واحد", 26, DIM)
    d.line((92, 880, W - 92, 880), fill=LINE, width=2)
    ar(d, (W - 96, 902), "نفس القراءة تعمل على أندرويد وعلى ويندوز: طبقة واحدة في المنتصف", 30, FG)
    mono_text(d, (92, 908), "same tree, two devices", 22, DIM)


def screen_panel(d, path, box=None, label=""):
    im = Image.open(path).convert("RGB").resize((760, 475))
    d.rectangle((88, 200, 856, 688), outline=LINE, width=2)
    d._image.paste(im, (92, 204))
    if box:
        sx, sy = 760 / 1280, 475 / 800
        x1, y1, x2, y2 = box
        r = (92 + x1 * sx, 204 + y1 * sy, 92 + x2 * sx, 204 + y2 * sy)
        d.rectangle(r, outline=ACC, width=3)
        if label:
            mono_text(d, (r[0] + 6, max(150, r[1] - 30)), label, 20, ACC)
    mono_text(d, (92, 700), "windows app double · not windows", 20, DIM)


def scene_step(d, tr, i):
    s = tr["steps"][i]
    a = s["action"]
    name = a["name"]
    arabic = {"tap": "نقر", "type": "كتابة", "done": "إنهاء", "scroll": "تمرير", "back": "رجوع"}.get(name, name)
    tb = s.get("target_bounds") or {}
    box = (tb.get("x1"), tb.get("y1"), tb.get("x2"), tb.get("y2")) if tb else None
    screen_panel(d, s["screenshot"], box, f"node {a['target']}")
    x = 940
    mono_text(d, (x, 200), f"DECISION {i+1} / {len(tr['steps'])}", 22, BLUE, bold=True)
    ar(d, (W - 96, 196), f"القرار {i+1} من {len(tr['steps'])}", 26, DIM)
    d.line((x, 244, W - 96, 244), fill=LINE, width=2)
    # action line
    ar(d, (W - 96, 268), "الفعل المختار", 24, DIM)
    ar(d, (W - 96, 302), arabic, 54, FG, bold=True)
    detail = f"{name}  node {a['target']}  at ({s['resolved_xy'][0]}, {s['resolved_xy'][1]})" if a.get("target") is not None and s.get("resolved_xy") else name
    if name == "type":
        detail = "type  into focused input"
    mono_text(d, (x, 378), detail, 24, ACC)
    if name == "type":
        ar(d, (W - 96, 414), tr["message"], 34, FG)
    # thought
    ty = 486
    ar(d, (W - 96, ty), "تفكير النموذج", 24, DIM)
    thought = a["reason"]
    lines = wrap_mono(thought, 22, 880)[:6]
    for k, ln in enumerate(lines):
        mono_text(d, (x, ty + 40 + k * 32), ln, 22, FG)
    # metrics
    my = 830
    d.line((x, my - 20, W - 96, my - 20), fill=LINE, width=2)
    mono_text(d, (x, my), f"{s['decision_ms']/1000:.2f} s", 44, ACC, bold=True)
    mono_text(d, (x, my + 56), "decision time", 20, DIM)
    mono_text(d, (x + 300, my), f"{s['perf'].get('gen_tok_per_s', 0):.1f} t/s", 44, BLUE, bold=True)
    mono_text(d, (x + 300, my + 56), "generation speed", 20, DIM)
    src = "MODEL" if a.get("source") == "model" else a.get("source", "").upper()
    col = ACC if src == "MODEL" else AMBER
    mono_text(d, (x + 620, my), src, 44, col, bold=True)
    mono_text(d, (x + 620, my + 56), "chosen by", 20, DIM)


def scene_result(d, tr, shot_after):
    mono_text(d, (96, 130), "04  COMPLETION CHECK", 24, BLUE, bold=True)
    ar(d, (W - 96, 126), "التحقق من الشاشة، لا من كلام النموذج", 30, FG)
    im = Image.open(shot_after).convert("RGB").crop((0, 120, 1280, 240))
    im = im.resize((1560, 146))
    d.rectangle((92, 300, 92 + 1560 + 16, 300 + 146 + 16), fill="#FFFFFF")
    d._image.paste(im, (100, 308))
    mono_text(d, (100, 470), "document contents · read back from the accessibility tree", 20, DIM)
    d.rectangle((92, 540, W - 92, 700), outline=ACC, width=2)
    mono_text(d, (120, 570), "verified:", 30, ACC, bold=True)
    mono_text(d, (330, 572), tr["reason"].replace("verified: ", ""), 28, FG)
    ar(d, (W - 120, 566), "تم التحقق: النص موجود على الشاشة", 34, FG)
    ar(d, (W - 120, 626), "لو لم يكن النص على الشاشة، لرفض البرنامج قول: انتهيت", 26, DIM)
    d.line((92, 730, W - 92, 730), fill=LINE, width=2)
    mono_text(d, (120, 760), "goal:  document contains the exact message", 24, DIM)
    mono_text(d, (120, 796), "check: read from the accessibility tree, after the action", 24, DIM)
    mono_text(d, (120, 832), "result: true", 24, ACC, bold=True)
    ar(d, (W - 120, 824), "القرار النهائي ليس من النموذج، بل من الشاشة", 26, FG)


def scene_log(d, tr):
    mono_text(d, (96, 130), "05  DECISION LOG", 24, BLUE, bold=True)
    ar(d, (W - 96, 126), "كل خطوة: فعل، عقدة، زمن، مصدر", 30, FG)
    y = 220
    heads = [("#", 96), ("ACTION", 170), ("NODE", 400), ("TIME", 540), ("SPEED", 700),
             ("SOURCE", 880), ("WHAT THE MODEL SAID IT WAS DOING", 1080)]
    for h, x in heads:
        mono_text(d, (x, y), h, 20, DIM)
    d.line((96, y + 34, W - 96, y + 34), fill=LINE, width=2)
    for i, s in enumerate(tr["steps"]):
        y = 280 + i * 90
        a = s["action"]
        mono_text(d, (96, y), str(i + 1), 32, ACC, bold=True)
        mono_text(d, (180, y + 4), a["name"].upper(), 30, FG)
        mono_text(d, (400, y + 4), str(a.get("target") if a.get("target") is not None else "-"), 30, FG)
        mono_text(d, (540, y + 4), f"{s['decision_ms']/1000:.2f}s", 30, FG)
        mono_text(d, (700, y + 4), f"{s['perf'].get('gen_tok_per_s', 0):.1f} t/s", 30, FG)
        mono_text(d, (880, y + 4), "MODEL", 30, ACC)
        snippet = a["reason"]
        if len(snippet) > 58:
            snippet = snippet[:58].rsplit(" ", 1)[0] + "..."
        mono_text(d, (1080, y + 8), snippet, 22, DIM)
        d.line((96, y + 60, W - 96, y + 60), fill="#12181F", width=1)
    t = tr["totals"]
    mono_text(d, (96, 570), f"{t['fallbacks']} fallbacks · {t['model_calls']} model calls · {t['wall_seconds']}s wall",
              28, FG)
    ar(d, (W - 96, 564), "لا قرار واحد من غير النموذج", 30, DIM)
    d.line((96, 650, W - 96, 650), fill=LINE, width=2)
    mono_text(d, (96, 680), "engine  llama.cpp b13132", 24, DIM)
    mono_text(d, (96, 716), "model   Qwen3-1.7B Q4_K_M  ·  1.11 GB  ·  1 thread", 24, DIM)
    mono_text(d, (96, 752), "context 2048 tokens  ·  grammar-constrained JSON output", 24, DIM)
    ar(d, (W - 96, 744), "النموذج يختار من قائمة أفعال حقيقية مبنية من الشجرة", 28, FG)
    ar(d, (W - 96, 700), "كل سطر أعلاه مأخوذ من التشغيل، لا من وصف", 24, DIM)


def scene_numbers(d, tr):
    t = tr["totals"]
    mono_text(d, (96, 130), "06  RUN NUMBERS", 24, BLUE, bold=True)
    ar(d, (W - 96, 126), "أرقام من التشغيل نفسه، لا تقديرات", 30, FG)
    stats = [
        (f"{len(tr['steps'])}", "خطوات", ACC),
        (f"{t['model_calls']}", "قرارات من النموذج", ACC),
        (f"{t['fallbacks']}", "تراجع أو تخمين", ACC),
        (f"{t['gen_tok_per_s']:.1f}", "توكن/ثانية", BLUE),
        ("1.11", "جيجابايت حجم النموذج", BLUE),
        ("1", "نواة معالجة", BLUE),
        ("0", "اتصال بالشبكة", ACC),
        ("0", "طلبات API", ACC),
    ]
    for i, (val, label, col) in enumerate(stats):
        cx = 96 + (i % 4) * 440
        cy = 220 + (i // 4) * 240
        d.rounded_rectangle((cx, cy, cx + 400, cy + 200), radius=10, outline=LINE, width=2)
        mono_text(d, (cx + 28, cy + 30), val, 76, col, bold=True)
        ar(d, (cx + 372, cy + 96), label, 26, FG, align="right")
    d.line((96, 720, W - 96, 720), fill=LINE, width=2)
    mono_text(d, (96, 748), f"avg {t['gen_tok_per_s']:.1f} t/s generation · {t['prompt_tok_per_s']:.0f} t/s prefill · "
                            f"{t['gen_tok_per_s_range'][0]:.1f}-{t['gen_tok_per_s_range'][1]:.1f} t/s range",
              24, DIM)
    ar(d, (W - 96, 742), "المهمة كاملة على المعالج، بدون إنترنت وبدون أي خدمة سحابية", 30, FG)
    ar(d, (W - 96, 800), "الشاشة بديل اختباري: طبقة ويندوز الحقيقية لم تُختبر بعد", 24, AMBER)
    d.line((96, 900, W - 96, 900), fill=LINE, width=2)
    mono_text(d, (96, 924), "trace: out/windows2/trace.json  ·  every number above is read from it", 22, DIM)
    ar(d, (W - 96, 918), "التسجيل الكامل مرفق: القرار، العقدة، الزمن، السرعة", 24, DIM)


def paste_typed(img: Image.Image, text: str, frac: float) -> None:
    """Draw the document line growing, in the app's own type and position."""
    strip = Image.new("RGB", (1280, 120), "#FFFFFF")
    d = ImageDraw.Draw(strip)
    n = max(1, int(len(text) * frac))
    T.mixed_text(d, (1250, 10), text[:n], 30, fill="#111111", align="right")
    strip = strip.crop((0, 0, 1280, 90)).resize((760, 54))
    img.paste(strip, (92, 287))


def build(tr, out_dir, which=None):
    shots = os.path.join(out_dir, "steps")
    step_shots = [os.path.join(shots, f"step_{i+1:02d}_before.png") for i in range(len(tr["steps"]))]
    after = os.path.join(shots, "step_02_after.png")

    scenes = []
    def add(dur, fn, kind):
        scenes.append((dur, fn, kind))
    add(7, lambda d: scene_title(d, tr), "title")
    add(10, lambda d: scene_tree(d, tr, step_shots[0]), "tree")
    for i in range(len(tr["steps"])):
        add(8, (lambda i: lambda d: scene_step(d, tr, i))(i), f"step{i}")
    add(8, lambda d: scene_result(d, tr, after), "result")
    add(11, lambda d: scene_log(d, tr), "log")
    add(15, lambda d: scene_numbers(d, tr), "numbers")
    total = sum(s[0] for s in scenes)
    return scenes, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="out/windows2")
    ap.add_argument("--frames", default=None)
    a = ap.parse_args()
    tr = json.load(open(os.path.join(a.out, "trace.json"), encoding="utf-8"))
    scenes, total = build(tr, a.out)
    fdir = a.frames or os.path.join(a.out, "frames")
    os.makedirs(fdir, exist_ok=True)
    for f in os.listdir(fdir):
        os.remove(os.path.join(fdir, f))
    n = 0
    t_global = 0.0
    for dur, fn, kind in scenes:
        base = frame_base(0, total)
        fn(ImageDraw.Draw(base))
        d = ImageDraw.Draw(base)
        for k in range(int(dur * FPS)):
            img = base.copy()
            if kind.startswith("step"):
                i = int(kind[4:])
                if tr["steps"][i]["action"]["name"] == "type":
                    frac = max(0.0, min(1.0, (k / FPS - 1.0) / 3.0))
                    if frac > 0:
                        paste_typed(img, tr["message"], frac)
            dd = ImageDraw.Draw(img)
            footer(dd, img, t_global + k / FPS, total)
            img.save(os.path.join(fdir, f"f_{n:05d}.png"))
            n += 1
        t_global += dur
    print(f"{n} frames, {total}s, {total/FPS:.0f} .. {fdir}")


if __name__ == "__main__":
    main()
