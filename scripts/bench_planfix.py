#!/usr/bin/env python3
"""Does one correction in the plan preview improve the next run? Measured.

No model is involved here: the planner is a stub that always picks the wrong
button (إرسال) when it is asked, so the only thing that can make run 2 right is
the rule the user taught in the preview. That makes the number stable and the
credit unambiguous.

Written to out/bench/planfix.json.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone import plan as plan_mod
from aphone.corrections import CorrectionStore, CorrectedPlanner
from aphone.schema import Action, Bounds, Element, Screen

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "out", "bench", "planfix.json")

RIGHT = "حفظ"


def el(i, c, t="", r="", cl=False, ed=False, box=(0, 0, 10, 10)):
    return Element(idx=i, class_name=c, text=t, resource_id=r, clickable=cl,
                   editable=ed, bounds=Bounds(*box))


def screen(package="notepad.exe"):
    return Screen([el(0, "Edit", "", "doc", ed=True, box=(0, 60, 900, 600)),
                   el(1, "Button", "إرسال", "send", cl=True, box=(20, 700, 200, 740)),
                   el(2, "Button", "حفظ", "save", cl=True, box=(360, 700, 540, 740)),
                   el(3, "Button", "إلغاء", "cancel", cl=True, box=(700, 700, 880, 740))],
                  width=900, height=800, package=package)


class WrongStub:
    """A planner that always taps إرسال. It is the thing a correction fixes."""

    def __init__(self):
        self.cfg = None
        self.model_calls = 0
        self.calls = 0

    def plan(self, task, scr, history, *args, **kwargs):
        self.calls += 1
        self.model_calls += 1
        target = next(e.idx for e in scr.elements if e.label == "إرسال")
        return Action(name="tap", target=target, reason="الموديل اختار إرسال")


def label_of(scr, action):
    if action is None or action.target is None:
        return ""
    e = scr.get(action.target)
    return e.label if e is not None else ""


def run(planner, task, scr):
    t0 = time.perf_counter()
    act = planner.plan(task, scr, [])
    dt = (time.perf_counter() - t0) * 1000
    return {"task": task, "picked": label_of(scr, act), "right": label_of(scr, act) == RIGHT,
            "ms": round(dt, 3), "model_calls": getattr(planner, "model_calls", 0)}


def main():
    work = tempfile.mkdtemp()
    store = CorrectionStore(os.path.join(work, "corrections.json"))
    scr = screen()

    # ---- before: one run of the task, nothing taught
    before = run(CorrectedPlanner(WrongStub(), store), "احفظ الملف", scr)

    # ---- the user corrects step 1 in the preview, in place
    p = plan_mod.make("احفظ الملف", store=store)
    fix = plan_mod.correct(p, 1, "دوس حفظ", store=store, screen=scr)
    preview = plan_mod.render(plan_mod.make("احفظ الملف", store=store, screen=scr))

    # ---- after: the same task, and two phrasings it was never taught
    after = []
    for task in ("احفظ الملف", "خزن الملف", "سيف الملف"):
        after.append(run(CorrectedPlanner(WrongStub(), store), task, scr))

    # ---- near misses: a save rule must stay out of these
    near = []
    for task in ("ابعت الملف", "مش عايز احفظ", "احفظ وابعت"):
        near.append(run(CorrectedPlanner(WrongStub(), store), task, scr))

    other_app = run(CorrectedPlanner(WrongStub(), store), "احفظ الملف", screen("wordpad.exe"))

    data = {
        "note": ("stub planner, no model: it always taps إرسال, so any right answer "
                 "after the correction comes from the rule the user taught"),
        "before": before,
        "correction": {"step": 1, "said": "دوس حفظ", "learned": fix.get("learned"),
                       "preview_line": [ln for ln in preview.splitlines() if "اتعلمتها" in ln]},
        "after": after,
        "near_misses": near,
        "other_program": other_app,
        "wrong_before": 0 if before["right"] else 1,
        "wrong_after": sum(0 if r["right"] else 1 for r in after),
        "false_applications": sum(1 for r in near if r["right"]) + (1 if other_app["right"] else 0),
        "model_calls_before": before["model_calls"],
        "model_calls_after": sum(r["model_calls"] for r in after),
        "ms_before": before["ms"],
        "ms_after_mean": round(sum(r["ms"] for r in after) / len(after), 3),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: data[k] for k in ("wrong_before", "wrong_after", "false_applications",
                                          "model_calls_before", "model_calls_after",
                                          "ms_before", "ms_after_mean")}, ensure_ascii=False))
    print(preview)
    return 0


if __name__ == "__main__":
    sys.exit(main())
