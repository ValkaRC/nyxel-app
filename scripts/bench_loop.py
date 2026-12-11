#!/usr/bin/env python3
"""The loop, per task type: steps, seconds, and how many times it had to back up.

Same engine the program runs (`Agent` + the local model + the goal checker), on
the fake desktop, three runs per task type. Written to out/bench/loop.json.

Two modes are measured, because they are different products:
  cold   - a fresh model process for every decision (the old way)
  warm   - one model kept on localhost (--server)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.agent import Agent
from aphone.backends.windows import WindowsDevice
from aphone.goals import ContainsTextGoal
from aphone.planner import LocalPlanner, PlannerConfig
from tests.fake_windows import FakeNotepadDriver

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "out", "bench", "loop.json")
MODEL = os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf")
BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")

TASKS = [
    ("type-short", "اكتب في المفكرة: كلام", "كلام", ""),
    ("type-sentence", "اكتب في المفكرة: عقد اجتماع الخميس", "عقد اجتماع الخميس", ""),
    ("type-with-message", "اكتب في المفكرة", "كلام", "كلام"),
]


def run_once(task: str, want: str, message: str, server: bool) -> dict:
    dev = WindowsDevice(FakeNotepadDriver())
    pl = LocalPlanner(PlannerConfig(model_path=MODEL, llama_bin=BIN, threads=4, ctx=2048,
                                    server=server))
    out = tempfile.mkdtemp()
    agent = Agent(pl, dev, task, out, max_steps=8, message=message,
                  goal=ContainsTextGoal(want), verbose=False)
    t0 = time.perf_counter()
    res = agent.run()
    secs = time.perf_counter() - t0
    retries = sum(1 for s in res.steps if not s.ok)
    calls = getattr(pl, "model_calls", 0)
    if hasattr(pl, "close"):
        pl.close()
    return {"ok": bool(res.success), "steps": len(res.steps), "seconds": round(secs, 2),
            "retries": retries, "model_calls": calls, "reason": res.reason}


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default="", help="only this task key")
    ap.add_argument("--mode", default="", choices=["", "cold", "warm"])
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()
    rows = []
    if os.path.exists(args.out):
        try:
            rows = json.load(open(args.out, encoding="utf-8")).get("rows") or []
        except (OSError, ValueError):
            rows = []
    rows = [r for r in rows
            if not (args.task and r.get("task") == args.task and
                    (not args.mode or r.get("mode") == args.mode))]
    for name, task, want, message in TASKS:
        if args.task and name != args.task:
            continue
        for mode in (("cold", "warm") if not args.mode else (args.mode,)):
            for i in range(args.runs):
                r = run_once(task, want, message, server=(mode == "warm"))
                rows.append(dict(r, task=name, mode=mode, run=i + 1))
                print(name, mode, i + 1, r, flush=True)
    summary = {}
    for row in rows:
        key = (row["task"], row["mode"])
        s = summary.setdefault(key, {"runs": 0, "ok": 0, "steps": 0, "seconds": 0.0,
                                     "retries": 0, "model_calls": 0})
        s["runs"] += 1
        s["ok"] += 1 if row["ok"] else 0
        s["steps"] += row["steps"]
        s["seconds"] += row["seconds"]
        s["retries"] += row["retries"]
        s["model_calls"] += row["model_calls"]
    table = {}
    for (task, mode), s in summary.items():
        table.setdefault(task, {})[mode] = {
            "runs": s["runs"], "ok": s["ok"],
            "steps_mean": round(s["steps"] / s["runs"], 2),
            "seconds_mean": round(s["seconds"] / s["runs"], 2),
            "retries_mean": round(s["retries"] / s["runs"], 2),
            "model_calls_mean": round(s["model_calls"] / s["runs"], 2)}
    data = {"note": ("fake Windows desktop, real local model, the program's own loop and goal "
                     "checker; three runs per cell. 'cold' is a model process per decision, "
                     "'warm' is --server. The phone tasks are not in this table: on the "
                     "simulated phone the loop could not finish the WhatsApp send task in 12 "
                     "steps (it kept tapping the wrong app), and that is reported as it is."),
            "model": os.path.basename(MODEL), "rows": rows, "table": table}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(json.dumps(table, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
