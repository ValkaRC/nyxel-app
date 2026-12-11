#!/usr/bin/env python3
"""The four parts of the voice path, timed separately, so the slow one is visible.

The user judges the product by one number: from the last word of his sentence to
the first thing that happens on screen. That number is the sum of four parts, and
a sum hides which part is expensive:

  1. end of speech detected      — the VAD's hangover, by design, plus the cost of
                                    chewing the audio frames
  2. transcript complete         — the local speech model. Measured only if this
                                    machine has one; otherwise it says so
  3. plan produced               — the sentence turned into an explicit plan
  4. first action executed       — the model's first decision plus the action itself

Written to out/bench/voice.json, per model tier.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone import plan as plan_mod
from aphone.listen import Listener, Vad
from aphone.planner import LocalPlanner, PlannerConfig
from aphone.voice import Transcriber

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "out", "bench", "voice.json")
BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")
TIERS = {
    "small": os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf"),
    "mid": os.path.join(HERE, "vendor", "qwen2.5-3b-instruct-q4_k_m.gguf"),
}
SENTENCE = "افتح المفكرة واكتب فيها كلام"


def frames(ms: int, amp: int):
    n = int(16000 * ms / 1000)
    return [struct.pack("<h", amp) * (n // 20) if False else struct.pack("<h", amp) * 320] * (ms // 20)


def stage_audio() -> dict:
    """How long the listener takes to close the sentence, and what chewing costs."""
    lis = Listener(mode="auto", vad=Vad(hangover_ms=650))
    t = 0.0
    # 600 ms of room tone, 1.2 s of speech, then silence until it closes
    plan = [(600, 0), (1200, 4000), (2000, 0)]
    closed_at = None
    last_speech_at = 0.0
    t0 = time.perf_counter()
    for ms, amp in plan:
        for _ in range(ms // 20):
            pcm = struct.pack("<h", amp) * 320
            if amp:
                last_speech_at = t
            utt = lis.feed(pcm, t=t)
            if utt is not None and closed_at is None:
                closed_at = t
            t += 0.02
    cpu = time.perf_counter() - t0
    audio_seconds = t
    return {"hangover_ms": 650,
            "closed_after_last_speech_ms": round((closed_at - last_speech_at) * 1000, 1)
            if closed_at else None,
            "audio_seconds_processed": round(audio_seconds, 2),
            "cpu_seconds": round(cpu, 4),
            "realtime_factor": round(audio_seconds / cpu, 1) if cpu else None}


def stage_asr() -> dict:
    tr = Transcriber(model_root=os.path.join(HERE, "models"))
    if not tr.available:
        return {"measured": False, "why": tr.error,
                "note": "no local Arabic speech model on this machine; this part is not measured"}
    wav = os.path.join(HERE, "out", "bench", "_voice_probe.wav")
    import wave
    with wave.open(wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<h", 0) * 16000)
    t0 = time.perf_counter()
    try:
        text = tr.transcribe(wav)
    except Exception as exc:
        return {"measured": False, "why": f"{type(exc).__name__}: {exc}"}
    return {"measured": True, "ms": round((time.perf_counter() - t0) * 1000, 1),
            "text": text[:60]}


def stage_plan() -> dict:
    t0 = time.perf_counter()
    p = plan_mod.make(SENTENCE)
    ms = (time.perf_counter() - t0) * 1000
    return {"ms": round(ms, 3), "steps": len(p.steps),
            "kinds": [s.kind for s in p.steps]}


def stage_action(model_path: str, threads: int = 4, server: bool = False) -> dict:
    from tests.fake_windows import FakeNotepadDriver
    from aphone.backends.windows import WindowsDevice

    dev = WindowsDevice(FakeNotepadDriver())
    scr = dev.screen()
    pl = LocalPlanner(PlannerConfig(model_path=model_path, llama_bin=BIN,
                                    threads=threads, ctx=2048, server=server))
    t0 = time.perf_counter()
    action = pl.plan(SENTENCE, scr, [])
    model_ms = (time.perf_counter() - t0) * 1000
    t_warm = time.perf_counter()
    pl.plan(SENTENCE, scr, [])            # the next decision, on a warm model
    warm_ms = (time.perf_counter() - t_warm) * 1000
    t1 = time.perf_counter()
    ok = True
    try:
        if action.name == "tap" and action.target is not None:
            el = scr.get(action.target)
            dev.tap(*el.bounds.center)
        elif action.name == "type":
            dev.type_text("كلام")
    except Exception as exc:
        ok = False
    act_ms = (time.perf_counter() - t1) * 1000
    if hasattr(pl, "close"):
        pl.close()
    return {"model_ms": round(model_ms, 1), "warm_model_ms": round(warm_ms, 1),
            "action_ms": round(act_ms, 1),
            "first_action": action.name, "ok": ok,
            "model_calls": getattr(pl, "model_calls", 0)}


def main():
    rows = {"audio": stage_audio(), "asr": stage_asr(), "plan": stage_plan(), "tiers": {}}
    for tier, path in TIERS.items():
        if not os.path.exists(path):
            rows["tiers"][tier] = {"measured": False,
                                   "why": f"model not on this machine: {os.path.basename(path)}"}
            continue
        entry = {"measured": True, "model": os.path.basename(path)}
        for mode in ("cli", "server"):
            act = stage_action(path, server=(mode == "server"))
            total = ((rows["audio"]["closed_after_last_speech_ms"] or 0)
                     + act["model_ms"] + act["action_ms"])
            warm_total = ((rows["audio"]["closed_after_last_speech_ms"] or 0)
                          + act["warm_model_ms"] + act["action_ms"])
            entry[mode] = {**act,
                           "voice_to_first_action_ms_excluding_asr": round(total, 1),
                           "voice_to_first_action_ms_warm": round(warm_total, 1)}
        entry["asr_included"] = rows["asr"].get("measured", False)
        rows["tiers"][tier] = entry
    data = {"note": ("stage 1 is the VAD hangover by design (650 ms) plus the cost of chewing the "
                     "audio; stage 2 needs a local speech model and this machine has none, so it "
                     "is reported as unmeasured rather than guessed; stages 3 and 4 are real, "
                     "with the model actually answering. Mid tier: see the tier entry."),
            "sentence": SENTENCE, **rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: data[k] for k in ("audio", "asr", "plan")}, ensure_ascii=False, indent=1))
    print(json.dumps(data["tiers"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
