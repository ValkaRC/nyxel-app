"""Assemble the annotated stills into a short mp4 with intro and outro cards."""
from __future__ import annotations

import json
import os
import tempfile
import subprocess

from PIL import Image, ImageDraw

from sim import theme as T

W, H = 1920, 1080
INK, PANEL, LINE, MUTED, DIM, WHITE = "#0E1116", "#151C25", "#232C38", "#8A97A6", "#5E6B7A", "#F2F5F8"
BLUE, AMBER, GREEN, RED = "#4C9AFF", "#FFB020", "#2ECC71", "#FF453A"


def _bg():
    img = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=(int(11 + 7 * t), int(15 + 9 * t), int(21 + 13 * t)))
    return img


def _stamp(d, text, colour=AMBER):
    T.mixed_text(d, (56, H - 96), text, 22, bold=True, fill=colour)


def intro_card(trace: dict, meta: dict) -> Image.Image:
    img = _bg()
    d = ImageDraw.Draw(img)
    T.mixed_text(d, (56, 150), "A phone agent that runs offline", 64, bold=True, fill=WHITE)
    T.mixed_text(d, (56, 250), "It reads the Android screen as text and drives it with a small local model.", 30, fill=MUTED)
    d.rounded_rectangle((56, 340, W - 56, 560), radius=16, fill=PANEL, outline=LINE, width=1)
    T.mixed_text(d, (90, 366), "TASK", 18, bold=True, fill=DIM)
    T.mixed_text(d, (W - 90, 366), trace["task"], 40, bold=True, fill=WHITE, align="right")
    T.mixed_text(d, (90, 432), "MESSAGE", 18, bold=True, fill=DIM)
    T.mixed_text(d, (W - 90, 432), trace.get("message", ""), 34, fill="#D8E0E8", align="right")
    rows = [("Model", f"{meta['model']}  {meta['quant']}"),
            ("Where it runs", "this machine's CPU, one thread, no network, no API"),
            ("Screen source", "accessibility tree (uiautomator XML), never pixels"),
            ("Device", "SIMULATED Android screen - no physical phone in this run")]
    y = 610
    for k, v in rows:
        T.mixed_text(d, (56, y), k.upper(), 17, bold=True, fill=DIM)
        T.mixed_text(d, (360, y - 4), v, 26, fill=WHITE)
        y += 52
    d.rounded_rectangle((56, H - 150, 560, H - 96), radius=8, fill="#2A1D05")
    T.mixed_text(d, (74, H - 144), "SIMULATED DEVICE", 22, bold=True, fill=AMBER)
    return img


def outro_card(trace: dict, meta: dict) -> Image.Image:
    img = _bg()
    d = ImageDraw.Draw(img)
    ok = trace["success"]
    d.rounded_rectangle((56, 110, 620, 166), radius=8, fill="#0E2A1B" if ok else "#2A1010")
    T.mixed_text(d, (74, 118), "TASK VERIFIED COMPLETE" if ok else "NOT COMPLETED", 24, bold=True,
                 fill=GREEN if ok else RED)
    T.mixed_text(d, (56, 196), trace["task"], 42, bold=True, fill=WHITE)
    T.mixed_text(d, (56, 252), f'«{trace.get("message","")}»', 28, fill="#D8E0E8")

    steps = trace["steps"]
    chosen = [s for s in steps if s["action"].get("source") == "model"]
    T.mixed_text(d, (56, 330), f"{len(steps)} steps  ·  {len(chosen)} chosen by the model  ·  "
                               f"{trace['seconds']:.0f} s wall clock", 26, fill=MUTED)
    T.mixed_text(d, (56, 368), "the stop was confirmed by checking the screen, not by trusting the model",
                 22, fill=DIM)

    y = 430
    T.mixed_text(d, (56, y), "WHAT IS REAL", 17, bold=True, fill=DIM)
    y += 28
    for line in ["Every step's choice came from Qwen3-1.7B on CPU, constrained to valid JSON.",
                 "The screen was read as uiautomator XML text, never as an image.",
                 "Each tap used the parsed element bounds and was checked afterwards."]:
        T.mixed_text(d, (56, y), "· " + line, 23, fill="#D8E0E8")
        y += 36

    y += 16
    T.mixed_text(d, (56, y), "WHAT IS NOT", 17, bold=True, fill=DIM)
    y += 28
    for line in ["The phone is simulated: no emulator could boot here (no KVM), no USB device.",
                 "Two of the nine choices were harmless detours, not a clean run.",
                 "No real phone has run this yet."]:
        T.mixed_text(d, (56, y), "· " + line, 23, fill="#D8E0E8")
        y += 36

    # final screen, proof side by side with the claim
    last = steps[-1].get("screenshot")
    if last and os.path.exists(last):
        ph = Image.open(last).convert("RGB")
        h = 700
        ph = ph.resize((int(ph.width * h / ph.height), h), Image.LANCZOS)
        img.paste(ph, (W - ph.width - 90, 150))
        d.rectangle((W - ph.width - 92, 148, W - 89, 851), outline="#2B3542", width=3)
        T.mixed_text(d, (W - 90, 116), "FINAL SCREEN", 17, bold=True, fill=DIM, align="right")

    _stamp(d, "SIMULATED DEVICE  ·  no physical phone was used")
    return img


def build(trace_path: str, frames: list[str], out_path: str, meta: dict,
          hold: float = 2.6, workdir: str = "") -> str:
    with open(trace_path, encoding="utf-8") as fh:
        trace = json.load(fh)
    workdir = workdir or os.path.join(tempfile.gettempdir(), "aphone-vid")
    os.makedirs(workdir, exist_ok=True)
    intro = os.path.join(workdir, "card_intro.png")
    outro = os.path.join(workdir, "card_outro.png")
    intro_card(trace, meta).save(intro)
    outro_card(trace, meta).save(outro)

    seq = [(intro, 3.0)] + [(f, hold) for f in frames] + [(outro, 5.0)]
    listing = os.path.join(workdir, "list.txt")
    with open(listing, "w", encoding="utf-8") as fh:
        for path, dur in seq:
            fh.write(f"file '{path}'\nduration {dur}\n")
        fh.write(f"file '{seq[-1][0]}'\n")
    cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listing,
           "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "medium",
           "-crf", "20", "-movflags", "+faststart", out_path]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=600)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ffmpeg did not finish in 10 minutes") from exc
    return out_path
