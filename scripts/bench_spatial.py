#!/usr/bin/env python3
"""Measure the repeat run, with and without the spatial cache.

Same task, same machine, same model. The only difference is whether the second
run may answer from memory. Numbers are written to out/bench/spatial.json.
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.agent import Agent
from aphone.backends.windows import WindowsDevice
from aphone.goals import ContainsTextGoal
from aphone.planner import LocalPlanner, PlannerConfig
from aphone.spatial import CachedPlanner, SpatialCache
from tests.fake_windows import FakeNotepadDriver

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf")
BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")
TASK = "اكتب في المفكرة الجملة دي: عقد اجتماع الخميس الساعة ١٠ صباحًا"
MESSAGE = "عقد اجتماع الخميس الساعة ١٠ صباحًا"


def one_run(cache_path: str, label: str, out_dir: str) -> dict:
    drv = FakeNotepadDriver()
    dev = WindowsDevice(drv)
    inner = LocalPlanner(PlannerConfig(model_path=MODEL, llama_bin=BIN, threads=1, ctx=2048))
    cache = SpatialCache(cache_path)
    planner = CachedPlanner(inner, cache)
    agent = Agent(planner, dev, TASK, out_dir, max_steps=6, message=MESSAGE,
                  goal=ContainsTextGoal(text=MESSAGE), verbose=False)
    t0 = time.time()
    res = agent.run()
    wall = time.time() - t0
    return {"label": label, "ok": res.success, "wall_s": round(wall, 2),
            "steps": len(res.steps), "model_calls": planner.model_calls,
            "cache_hits": planner.cache_hits, "typed": drv.doc_text == MESSAGE,
            "reason": res.reason}


def main():
    out = os.path.join(HERE, "out", "bench")
    os.makedirs(out, exist_ok=True)
    cache_path = os.path.join(out, "spatial.json")
    if os.path.exists(cache_path):
        os.remove(cache_path)
    cold_only_path = os.path.join(out, "empty2.json")
    if os.path.exists(cold_only_path):
        os.remove(cold_only_path)
    cold = one_run(cache_path, "cold (no memory)", os.path.join(out, "run-cold"))
    cold_only = one_run(cold_only_path, "cold again (no memory)", os.path.join(out, "run-cold2"))
    warm = one_run(cache_path, "warm (spatial memory)", os.path.join(out, "run-warm"))

    saved = round(cold["wall_s"] - warm["wall_s"], 2)
    pct = round(100.0 * saved / cold["wall_s"], 1) if cold["wall_s"] else 0.0
    report = {"task": TASK, "model": os.path.basename(MODEL), "runs": [cold, cold_only, warm],
              "baseline": cold["label"], "saved_s": saved, "saved_pct": pct,
              "model_calls_saved": cold["model_calls"] - warm["model_calls"]}
    with open(os.path.join(out, "spatial.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    for r in report["runs"]:
        print(f"{r['label']:28s} ok={r['ok']} wall={r['wall_s']:6.2f}s "
              f"model_calls={r['model_calls']} cache_hits={r['cache_hits']}")
    print(f"\nsaved {saved}s ({pct}%) on the repeat run, "
          f"{report['model_calls_saved']} model calls avoided")


if __name__ == "__main__":
    main()
