#!/usr/bin/env python3
"""What deliberate retrieval is worth on a screen with 4000 nodes.

One real mailbox-sized window: 3,800 rows, a toolbar, a focused search field, and
the button the task asks for sitting at the bottom. Two planners, same model:

  blind   - the screen as it comes, truncated by reading order (what we shipped)
  slice   - aphone/retrieve.py, which indexes everything and offers what the
            sentence points at

Measured: whether the right control was even offered, how big the prompt was, and
how long the model took. Numbers to out/bench/retrieval.json.
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.planner import LocalPlanner, PlannerConfig, candidates
from aphone.retrieve import RetrievingPlanner, slice_for
from aphone.schema import Bounds, Element, Screen

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf")
BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")
TASK = "احفظ الملف"


def big_screen(rows: int = 3800) -> Screen:
    elems = [
        Element(idx=0, class_name="MenuBar", text="", resource_id="menubar", bounds=Bounds(0, 0, 1400, 24)),
        Element(idx=1, class_name="Edit", text="", resource_id="search", editable=True, focused=True,
                clickable=True, bounds=Bounds(120, 40, 700, 70)),
        Element(idx=2, class_name="Button", text="إرسال", resource_id="send", clickable=True,
                bounds=Bounds(900, 760, 1040, 800)),
    ]
    for i in range(rows):
        elems.append(Element(idx=3 + i, class_name="ListItem", text=f"رسالة رقم {i} من محمد",
                             resource_id=f"row{i}", clickable=True,
                             bounds=Bounds(40, 90 + (i % 40) * 16, 900, 104 + (i % 40) * 16)))
    elems.append(Element(idx=3 + rows, class_name="Button", text="حفظ", resource_id="save",
                         clickable=True, bounds=Bounds(1060, 760, 1180, 800)))
    return Screen(elems, width=1400, height=820)


def main():
    out = os.path.join(HERE, "out", "bench")
    os.makedirs(out, exist_ok=True)
    screen = big_screen()
    want = 3 + 3800
    inner = LocalPlanner(PlannerConfig(model_path=MODEL, llama_bin=BIN, threads=1, ctx=2048))

    blind_choices, _ = candidates(screen, "")
    offered_blind = any(c.action.target == want for c in blind_choices)
    full_prompt = inner.build_prompt(TASK, screen, [], choices=blind_choices)
    print(f"blind: {len(screen.elements)} nodes, {len(blind_choices)} choices, "
          f"right control offered: {offered_blind}, prompt {len(full_prompt)} chars")

    t0 = time.time()
    blind = inner.plan(TASK, screen, [])
    blind_s = time.time() - t0
    blind_ok = blind.name == "tap" and blind.target == want
    print(f"blind: model chose {blind.name}/{blind.target} in {blind_s:.2f}s "
          f"{'ok' if blind_ok else 'WRONG'}")

    sl = slice_for(TASK, screen)
    retr_choices, _ = candidates(sl.screen, "")
    offered_slice = any(c.action.target == want for c in retr_choices)
    slice_prompt = inner.build_prompt(TASK, sl.screen, [], choices=retr_choices)
    print(f"slice: {sl.sent_nodes} of {sl.total_nodes} nodes, {len(retr_choices)} choices, "
          f"right control offered: {offered_slice}, prompt {len(slice_prompt)} chars")

    planner = RetrievingPlanner(inner)
    t0 = time.time()
    act = planner.plan(TASK, screen, [])
    slice_s = time.time() - t0
    slice_ok = act.name == "tap" and act.target == want
    print(f"slice: model chose {act.name}/{act.target} in {slice_s:.2f}s "
          f"{'ok' if slice_ok else 'WRONG'}")
    print("why offered:", [why for el, why in sl.picked if el.idx == want])

    report = {
        "model": os.path.basename(MODEL),
        "task": TASK,
        "nodes": len(screen.elements),
        "blind": {"choices": len(blind_choices), "right_offered": offered_blind,
                  "prompt_chars": len(full_prompt), "chosen": f"{blind.name}/{blind.target}",
                  "right": blind_ok, "seconds": round(blind_s, 2)},
        "slice": {"nodes_sent": sl.sent_nodes, "nodes_total": sl.total_nodes,
                  "choices": len(retr_choices), "right_offered": offered_slice,
                  "prompt_chars": len(slice_prompt), "chosen": f"{act.name}/{act.target}",
                  "right": slice_ok, "seconds": round(slice_s, 2),
                  "reason": next((why for el, why in sl.picked if el.idx == want), "")},
    }
    report["prompt_reduction_pct"] = round(100 * (1 - len(slice_prompt) / len(full_prompt)), 1)
    report["seconds_saved"] = round(blind_s - slice_s, 2)
    with open(os.path.join(out, "retrieval.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"\nprompt {len(full_prompt)} → {len(slice_prompt)} chars "
          f"({report['prompt_reduction_pct']}% smaller), "
          f"time {blind_s:.2f}s → {slice_s:.2f}s")


if __name__ == "__main__":
    main()
