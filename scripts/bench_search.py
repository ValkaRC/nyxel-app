#!/usr/bin/env python3
"""Search over states against the linear loop, on the same tasks and the same model.

Both sides run on the simulated phone, with the real local model, and both are
stopped by the same verification predicate — so neither can claim a win the
screen does not show.

Written to out/bench/search.json. Nothing here is scripted: the model really
answers, and the seconds are wall time on this machine at this hour.
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.agent import Agent
from aphone.device import SimDevice
from aphone.goals import SendMessageGoal
from aphone.graph import Graph, Searcher, action_key, fingerprint
from aphone.planner import LocalPlanner, PlannerConfig
from aphone.schema import Screen

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "out", "bench")
MODEL = os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf")
BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")
MESSAGE = "عايزين نتقابل بكرة"


@dataclass
class TypedGoal:
    """The search's and the loop's shared goal test: the text is really in a field."""
    want: str

    def check(self, screen: Screen) -> tuple[bool, str]:
        for e in screen.elements:
            if e.editable and self.want and self.want in (e.text or ""):
                return True, "النص مكتوب في الخانة"
        return False, "النص لسه مش مكتوب"


TASKS = [
    ("send", "ابعت لمريم رسالة فيها: " + MESSAGE,
     lambda: SendMessageGoal(contact="مريم", message=MESSAGE)),
    ("search", "ابحث عن مريم في واتساب", lambda: TypedGoal("مريم")),
]


def planner(threads: int = 4):
    return LocalPlanner(PlannerConfig(model_path=MODEL, llama_bin=BIN, threads=threads, ctx=2048))


def linear(task, goal, message, out_dir, max_steps=6):
    dev = SimDevice(out_dir=out_dir)
    pl = planner()
    agent = Agent(pl, dev, task, out_dir, max_steps=max_steps, message=message, goal=goal, verbose=False)
    t0 = time.perf_counter()
    res = agent.run()
    secs = time.perf_counter() - t0
    retries = sum(1 for s in res.steps if not s.ok)
    return {"method": "linear", "ok": bool(res.success), "steps": len(res.steps),
            "seconds": round(secs, 2), "retries": retries,
            "model_calls": getattr(pl, "model_calls", 0), "reason": res.reason,
            "final_fp": fingerprint(dev.screen())}


def search_run(task, goal, message, graph_path, repeat=False, max_steps=6):
    dev = SimDevice(out_dir=os.path.join(OUT, "search-frames"))
    pl = planner()
    graph = Graph(graph_path)

    def run_action(action):
        t0 = time.perf_counter()
        scr = dev.screen()
        if action.name == "tap" and action.target is not None:
            el = scr.get(action.target)
            if el is None:
                return scr, 0.0, False
            dev.tap(*el.bounds.center)
        elif action.name == "type":
            dev.type_text(message)
        else:
            return scr, 0.0, False
        return dev.screen(), time.perf_counter() - t0, True

    def replay(path, fp=""):
        dev.phone.screen = "home"
        for _fp, _key, act in path:
            run_action(act)
        return dev.screen(), 0.0, True

    run_action.replay = replay  # type: ignore[attr-defined]

    def heuristic(t, scr, keys):
        """The model ranks; it does not decide. One call, one ordering."""
        act = pl.plan(t, scr, [])
        pick = action_key(act, scr)
        rest = [k for k in keys if k != pick]
        return ([pick] if pick in keys else []) + rest

    start = dev.screen()
    start_fp = fingerprint(start)
    t0 = time.perf_counter()
    res = Searcher(graph, run_action, lambda scr: goal.check(scr), heuristic,
                   max_steps=max_steps, h_weight=1.5).run(start, task)
    secs = time.perf_counter() - t0
    out = {"method": "search-repeat" if repeat else "search", "ok": res.ok,
           "steps": res.steps, "seconds": round(secs, 2),
           "retries": res.backtracks, "backtracks": res.backtracks,
           "backtrack_depths": res.backtrack_depths, "replays": res.replays,
           "model_calls": getattr(pl, "model_calls", 0),
           "heuristic_calls": res.heuristic_calls,
           "heuristic_quality": res.to_dict()["heuristic_quality"],
           "reason": res.reason, "final_fp": fingerprint(dev.screen()),
           "start_fp": start_fp}
    return out, graph, dev


def lookup_run(task, goal, graph_path, start_fp, goal_fp):
    """The second run of the same task: a route that is already known."""
    graph = Graph(graph_path)
    route = graph.route(start_fp, goal_fp)
    if not route:
        return {"method": "lookup", "ok": False, "steps": 0, "seconds": 0.0,
                "reason": "no route remembered", "model_calls": 0}
    dev = SimDevice(out_dir=os.path.join(OUT, "search-frames"))
    t0 = time.perf_counter()
    steps = 0
    for edge in route:
        act = _rebuild(edge, dev.screen())
        if act is None:
            return {"method": "lookup", "ok": False, "steps": steps,
                    "seconds": round(time.perf_counter() - t0, 2),
                    "reason": "the remembered step no longer applies", "model_calls": 0}
        if act.name == "tap":
            el = dev.screen().get(act.target)
            if el is None:
                return {"method": "lookup", "ok": False, "steps": steps,
                        "seconds": round(time.perf_counter() - t0, 2),
                        "reason": "the control moved away", "model_calls": 0}
            dev.tap(*el.bounds.center)
        elif act.name == "type":
            dev.type_text(MESSAGE)
        steps += 1
    ok, why = goal.check(dev.screen())
    return {"method": "lookup", "ok": ok, "steps": steps,
            "seconds": round(time.perf_counter() - t0, 2), "reason": why,
            "model_calls": 0, "final_fp": fingerprint(dev.screen())}


def _rebuild(edge, screen: Screen):
    """Turn a remembered edge back into an action on the screen in front of us."""
    from aphone.match import normalize_label
    from aphone.schema import Action

    parts = edge.key.split(":")
    name, label = parts[0], (parts[1] if len(parts) > 1 else "")
    if name == "type":
        for e in screen.elements:
            if e.editable:
                return Action(name="type", target=e.idx, text=MESSAGE)
        return None
    for e in screen.elements:
        if normalize_label(e.label or e.resource_id) == label and e.clickable:
            return Action(name="tap", target=e.idx, label=e.label)
    return None


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default="", help="only this task key")
    ap.add_argument("--only", default="", help="comma list: linear,search,repeat,lookup")
    ap.add_argument("--max-steps", type=int, default=8)
    ap.add_argument("--out", default=os.path.join(OUT, "search.json"))
    args = ap.parse_args()
    only = {w.strip() for w in args.only.split(",") if w.strip()}
    os.makedirs(OUT, exist_ok=True)
    rows = []
    picked = [t for t in TASKS if not args.task or t[0] == args.task]
    for key, task, goal_of in picked:
        goal = goal_of()
        message = MESSAGE if key == "send" else "مريم"
        print(f"\n== {key}: {task}")
        if not only or "linear" in only:
            try:
                lin = linear(task, goal, message, os.path.join(OUT, "lin-" + key), args.max_steps)
            except Exception as exc:
                lin = {"method": "linear", "ok": False, "reason": f"{type(exc).__name__}: {exc}"}
            rows.append(dict(lin, task=key))
            print("  linear ", {k: lin.get(k) for k in ("ok", "steps", "seconds", "retries", "model_calls")}, flush=True)

        graph_path = os.path.join(OUT, f"graph-{key}.json")
        if (not only or "search" in only) and os.path.exists(graph_path):
            os.remove(graph_path)
        first = {}
        if not only or "search" in only:
            try:
                first, graph, dev = search_run(task, goal, message, graph_path, max_steps=args.max_steps)
            except Exception as exc:
                first = {"method": "search", "ok": False, "reason": f"{type(exc).__name__}: {exc}"}
            rows.append(dict(first, task=key))
            print("  search ", {k: first.get(k) for k in ("ok", "steps", "seconds", "backtracks",
                                                          "model_calls", "heuristic_quality")}, flush=True)

        if first.get("ok") and (not only or "repeat" in only or "lookup" in only):
            if not only or "repeat" in only:
                try:
                    again, _g, _d = search_run(task, goal, message, graph_path, repeat=True, max_steps=args.max_steps)
                except Exception as exc:
                    again = {"method": "search-repeat", "ok": False, "reason": str(exc)}
                rows.append(dict(again, task=key))
                print("  repeat ", {k: again.get(k) for k in ("ok", "steps", "seconds", "model_calls")}, flush=True)
            if not only or "lookup" in only:
                look = lookup_run(task, goal, graph_path, first["start_fp"], first["final_fp"])
                rows.append(dict(look, task=key))
                print("  lookup ", {k: look.get(k) for k in ("ok", "steps", "seconds", "model_calls")}, flush=True)

    summary = {}
    for row in rows:
        summary.setdefault(row["task"], {})[row["method"]] = {
            k: row.get(k) for k in ("ok", "steps", "seconds", "retries", "backtracks",
                                    "model_calls", "heuristic_quality", "reason")}
    data = {"note": ("simulated phone, real local model (Qwen3-1.7B Q4), same goal test on both "
                     "sides; seconds are wall time on this machine"),
            "model": os.path.basename(MODEL), "rows": rows, "summary": summary}
    path = args.out
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print("\n->", path)
    for task, methods in summary.items():
        print(task, {m: (v["ok"], v["steps"], v["seconds"]) for m, v in methods.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
