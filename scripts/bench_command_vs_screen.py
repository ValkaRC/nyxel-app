#!/usr/bin/env python3
"""Same task, two ways: by command and by driving the screen.

Task: write a note in Notepad. The command path writes the text to a file and
opens it (0 model calls). The screen path clicks the window, types, and checks
the result (3 model calls).

Honest limits of this measurement, stated here and in the report: this machine
has no notepad.exe, so the launch is recorded but not executed, and the file
write is real. The screen path runs against the Windows double used by the lab.
On the user's own machine both paths are real; the probe covers the screen path.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone import apps
from aphone.agent import Agent
from aphone.backends.windows import WindowsDevice
from aphone.goals import ContainsTextGoal
from aphone.planner import LocalPlanner, PlannerConfig
from tests.fake_windows import FakeNotepadDriver

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf")
BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")
MESSAGE = "عقد اجتماع الخميس الساعة ١٠ صباحًا"
TASK = f"اكتب في المفكرة: {MESSAGE}"


def main():
    out = os.path.join(HERE, "out", "bench")
    os.makedirs(out, exist_ok=True)
    work = tempfile.mkdtemp()
    target = os.path.join(work, "note.txt")

    # ---- by command
    t0 = time.time()
    res = apps.resolve(TASK)
    resolve_s = time.time() - t0
    wrote = None
    launched = None
    if res.by_command:
        cmd = res.command
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(MESSAGE)
        wrote = open(target, encoding="utf-8").read()
        # the launch itself is recorded here, not run: no notepad.exe on this box
        launched = [cmd.program] + [a.replace("{file}", target) for a in cmd.args]
    command_s = time.time() - t0
    print(f"command: {res.kind} ({res.why})")
    print(f"command: argv would be {launched}, file written and read back: {wrote == MESSAGE}")
    print(f"command: {command_s:.3f}s, 0 model calls, 0 screen steps")

    # ---- by screen
    drv = FakeNotepadDriver()
    dev = WindowsDevice(drv)
    inner = LocalPlanner(PlannerConfig(model_path=MODEL, llama_bin=BIN, threads=1, ctx=2048))
    agent = Agent(inner, dev, TASK, os.path.join(work, "run"), max_steps=6, message=MESSAGE,
                  goal=ContainsTextGoal(text=MESSAGE), verbose=False)
    t0 = time.time()
    run = agent.run()
    screen_s = time.time() - t0
    print(f"screen: ok={run.success} steps={len(run.steps)} model_calls={inner.calls} "
          f"{screen_s:.2f}s, text in the app: {drv.doc_text == MESSAGE}")

    report = {
        "task": TASK,
        "command": {"resolution": res.kind, "why": res.why, "argv": launched,
                    "file_matches": wrote == MESSAGE, "seconds": round(command_s, 3),
                    "model_calls": 0, "screen_steps": 0},
        "screen": {"ok": run.success, "steps": len(run.steps), "model_calls": inner.calls,
                   "seconds": round(screen_s, 2), "text_in_app": drv.doc_text == MESSAGE},
        "limit": "no notepad.exe on this machine: the launch is recorded, not executed; "
                 "the file write is real; the screen path runs on the Windows double",
    }
    report["seconds_saved"] = round(screen_s - command_s, 2)
    report["model_calls_saved"] = inner.calls
    with open(os.path.join(out, "command_vs_screen.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"\nsaved {report['seconds_saved']}s and {inner.calls} model calls by using the command")


if __name__ == "__main__":
    main()
