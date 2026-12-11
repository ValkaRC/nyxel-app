#!/usr/bin/env python3
"""What proving a step costs, and what a local replan saves.

Two numbers, both on a screen the size that hurt before (3,804 nodes):

* the cheap check, which stops at the first node that settles the question, against
  the naive way: scan the whole screen, then search it.
* the steps a changed screen forces us to decide again, local against full.

Written to out/bench/verify.json.
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.replan import PlannedStep, summary
from aphone.schema import Action, Bounds, Element, Screen
from aphone.verify import check, witness_for

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "out", "bench", "verify.json")
NODES = 3804


def big_screen(nodes: int = NODES, needle_at: int = 40) -> Screen:
    els = []
    for i in range(nodes):
        label = "الحفظ" if i == needle_at else f"عنصر {i}"
        els.append(Element(idx=i, class_name="Button", text=label, clickable=True,
                           bounds=Bounds(0, i, 10, i + 9)))
    return Screen(els, width=1080, height=2400, package="big.exe")


def naive_check(want: str, screen: Screen) -> dict:
    """The way it is easy to write: read everything, then look through it."""
    t0 = time.perf_counter()
    labels = [e.label for e in screen.elements]           # full read
    found = any(want in (lab or "") for lab in labels)    # then search
    ms = (time.perf_counter() - t0) * 1000
    return {"found": found, "nodes_read": len(labels), "ms": round(ms, 3)}


def main():
    screen = big_screen()
    empty = Screen([], width=1080, height=2400, package="big.exe")

    rows = {}
    # 1. a tap that makes a new label appear, found early in the tree
    w = witness_for(Action(name="tap", target=None, label="الحفظ"), empty)
    t0 = time.perf_counter()
    ok, why, examined = check(w, empty, screen)
    cheap_ms = (time.perf_counter() - t0) * 1000
    rows["appeared"] = {"witness": w.describe(), "ok": ok,
                        "nodes_examined": examined, "nodes_on_screen": len(screen.elements),
                        "ms": round(cheap_ms, 3),
                        "naive": naive_check("الحفظ", screen)}

    # 2. typing, proved by the field, which is near the top
    typed = Screen([Element(idx=0, class_name="Edit", editable=True, text="كلام",
                            bounds=Bounds(0, 0, 1080, 60))] + screen.elements[1:],
                   width=1080, height=2400, package="big.exe")
    w2 = witness_for(Action(name="type", text="كلام"), empty)
    t0 = time.perf_counter()
    ok2, why2, examined2 = check(w2, empty, typed)
    rows["text"] = {"witness": w2.describe(), "ok": ok2, "nodes_examined": examined2,
                    "nodes_on_screen": len(typed.elements),
                    "ms": round((time.perf_counter() - t0) * 1000, 3),
                    "naive": naive_check("كلام", typed)}

    # 3. a witness that is NOT on the screen: this is the worst case, and it must
    #    still be honest about it (the whole screen is read, and it says no)
    w3 = witness_for(Action(name="open", text="برنامج مش موجود"), empty)
    t0 = time.perf_counter()
    ok3, why3, examined3 = check(w3, empty, Screen(
        [Element(idx=i, class_name="Button", text=f"x{i}", clickable=True,
                 bounds=Bounds(0, i, 9, i + 9)) for i in range(NODES)],
        width=1080, height=2400, package="big.exe"))
    rows["absent"] = {"witness": w3.describe(), "ok": ok3, "nodes_examined": examined3,
                      "nodes_on_screen": NODES,
                      "ms": round((time.perf_counter() - t0) * 1000, 3)}

    # ---- local replanning, five shapes of trouble
    def el(i, t):
        return Element(idx=i, class_name="Button", text=t, clickable=True,
                       bounds=Bounds(0, i, 9, i + 9))

    plan = [PlannedStep("افتح واتساب", anchors=["واتساب"], produces=["المحادثات"]),
            PlannedStep("اختار مريم", anchors=["مريم"], depends_on=0),
            PlannedStep("اكتب الرسالة", anchors=["الرسالة"], produces=["كلام"]),
            PlannedStep("ابعت", anchors=["إرسال"], depends_on=2),
            PlannedStep("ارجع", anchors=["رجوع"]),
            PlannedStep("اقفل", anchors=["اقفل"])]
    full = Screen([el(i, t) for i, t in enumerate(
        ["واتساب", "مريم", "الرسالة", "إرسال", "رجوع", "اقفل"])], width=800, height=600)
    missing_send = Screen([el(i, t) for i, t in enumerate(
        ["واتساب", "مريم", "الرسالة", "رجوع", "اقفل"])], width=800, height=600)

    rows["replan"] = {
        "failed_step_2_on_full_screen": summary(plan, 2, full),
        "failed_step_2_send_button_gone": summary(plan, 2, missing_send),
        "failed_step_0_everything_gone": summary(plan, 0, Screen([], width=800, height=600)),
    }

    data = {"note": ("measured on this machine; the screen is synthetic but the size is the "
                     "size that hurt before (3,804 nodes). The Windows subtree read is not "
                     "measured here: no Windows. A 'changed' witness is cheap but weak — any new "
                     "label satisfies it — so when the exact label is known the check should ask "
                     "for that label, and then an absent witness costs a full read, which is the "
                     "'absent' row."),
            "screen_nodes": NODES, "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
