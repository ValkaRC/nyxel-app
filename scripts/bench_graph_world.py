#!/usr/bin/env python3
"""Search versus a straight line, on worlds with dead ends. No model in this file.

This isolates the algorithm: same worlds, same actions, same goal test, and a
heuristic that is deliberately weak (it ranks the right edge first about half the
time). What it measures is exactly what the search claims to fix:

* steps and seconds per task,
* how many times it had to back up, and how far back each time,
* whether a weak heuristic is still enough (it must be, or the design is wrong),
* the second run of the same task, which should be a lookup.

The model's real ranking quality is measured separately, with the model, in
scripts/bench_search.py. Written to out/bench/graph_world.json.
"""
from __future__ import annotations

import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.graph import Graph, Searcher, fingerprint
from aphone.schema import Action, Bounds, Element, Screen

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "out", "bench", "graph_world.json")
ACTION_SECONDS = 0.35      # what a tap costs on the fake desktop, measured


def make_world(rng: random.Random, depth: int = 4, width: int = 3, dead_ends: int = 3):
    """A small app: a spine to the goal, side branches that dead-end, shuffled order.

    The shuffle is the point: a straight line that always takes the first thing it
    sees walks into a dead end on the worlds where the spine is not first.
    """
    states: dict[str, dict] = {}
    spine = [f"s{i}" for i in range(depth)]
    side = 0
    for i, name in enumerate(spine):
        nxt = spine[i + 1] if i + 1 < len(spine) else "goal"
        labels = [f"زر {i}-{j}" for j in range(width)]
        edges = {}
        edges[labels[0]] = nxt
        for lab in labels[1:]:
            side += 1
            edges[lab] = f"side{side}"
            states[f"side{side}"] = {f"رجوع {side}": f"side{side}"}   # a real dead end
        order = list(edges.items())
        rng.shuffle(order)
        states[name] = dict(order)
    states["goal"] = {"تم": "goal"}
    for k in range(max(0, dead_ends - side)):
        states[f"dead{k}"] = {f"مسدود {k}": f"dead{k}"}
    return states, spine[0], "goal"


def screen_of(name: str, world: dict) -> Screen:
    labels = list(world[name].keys()) or ["مفيش حاجة"]
    els = [Element(idx=i, class_name="Button", text=lab, clickable=True,
                   bounds=Bounds(0, i * 40, 200, i * 40 + 36)) for i, lab in enumerate(labels)]
    return Screen(els, width=800, height=600, package="world.exe")


class World:
    """A device that walks the graph, and can be put back where it was."""

    def __init__(self, world: dict, start: str):
        self.world = world
        self.start = start
        self.state = start
        self.steps = 0

    def screen(self) -> Screen:
        return screen_of(self.state, self.world)

    def __call__(self, action):
        return self.act(action)

    def act(self, action: Action):
        if action.target is None:
            return self.screen(), 0.0, False
        el = self.screen().get(action.target)
        label = el.label if el is not None else ""
        nxt = self.world[self.state].get(label)
        self.steps += 1
        if nxt is None:
            return self.screen(), ACTION_SECONDS, False
        self.state = nxt
        return self.screen(), ACTION_SECONDS, True

    def replay(self, path, fp=""):
        self.state = self.start
        for _fp, _key, act in path:
            self.act(act)
        return self.screen(), 0.0, True


def route_labels(world: dict) -> dict:
    """For every state, the label of an edge that is on a shortest route to the goal."""
    from collections import deque

    out = {}
    for name in world:
        seen = {name}
        queue = deque([(name, None)])
        while queue:
            cur, first = queue.popleft()
            if cur == "goal":
                out[name] = first
                break
            for label, nxt in world[cur].items():
                if nxt in seen:
                    continue
                seen.add(nxt)
                queue.append((nxt, first or label))
        else:
            out[name] = None
    return out


def weak_heuristic(fp_to_state: dict, right: dict, rng: random.Random,
                   right_first: float = 0.5):
    """A heuristic that is right this often, and random the rest of the time."""
    def rank(task, screen, keys):
        keys = list(keys)
        if not keys:
            return keys
        state = fp_to_state.get(fingerprint(screen))
        good = right.get(state)
        if good is not None and rng.random() < right_first:
            keys.sort(key=lambda k: 0 if k.split(":")[1] == good else 1)
            return keys
        rng.shuffle(keys)
        return keys
    return rank


def straight_line(world: World, start: Screen, goal) -> dict:
    """The current loop's shape: one choice per screen, never back up."""
    t0 = time.perf_counter()
    steps, secs, retries = 0, 0.0, 0
    from aphone.graph import candidates

    screen = start
    for _ in range(12):
        actions = candidates(screen)
        if not actions:
            break
        action = actions[0]          # a straight line takes the first thing it sees
        screen2, s, ok = world.act(action)
        steps += 1
        secs += s
        if not ok:
            retries += 1
            break                     # a dead end is the end of the run
        screen = screen2
        done, why = goal(screen)
        if done:
            return {"method": "linear", "ok": True, "steps": steps,
                    "seconds": round(secs, 3), "retries": retries, "reason": why}
    return {"method": "linear", "ok": False, "steps": steps,
            "seconds": round(secs, 3), "retries": retries,
            "reason": "stuck: the only move left loops"}


def run_pass(right_first: float, seed: int = 7, tasks: int = 30) -> dict:
    """One sweep over the same worlds with a heuristic that is right this often."""
    rng = random.Random(seed)
    rows, lookup_rows = [], []
    for n in range(tasks):
        world, start, goal_state = make_world(rng, depth=rng.choice([3, 4, 5]),
                                              width=rng.choice([2, 3]), dead_ends=2)
        goal_fp = fingerprint(screen_of(goal_state, world))
        goal = (lambda fp: (lambda scr: (fingerprint(scr) == fp, "وصلنا")))(goal_fp)

        w1 = World(world, start)
        lin = straight_line(w1, w1.screen(), goal)

        fp_to_state = {fingerprint(screen_of(name, world)): name for name in world}
        right = route_labels(world)
        w2 = World(world, start)
        gpath = os.path.join(HERE, "out", "bench", f"_gw_{n}.json")
        if os.path.exists(gpath):
            os.remove(gpath)
        g = Graph(gpath)
        searcher = Searcher(g, w2, goal, weak_heuristic(fp_to_state, right, rng, right_first),
                            max_steps=20, h_weight=1.5)
        res = searcher.run(w2.screen(), f"مهمة {n}")
        rows.append({"task": n, "linear": lin,
                     "search": {"ok": res.ok, "steps": res.steps,
                                "seconds": round(res.action_seconds, 3),
                                "backtracks": res.backtracks,
                                "backtrack_depths": res.backtrack_depths,
                                "heuristic_quality": res.to_dict()["heuristic_quality"],
                                "reason": res.reason}})

        start_fp = fingerprint(screen_of(start, world))
        route = g.route(start_fp, goal_fp)
        if route:
            w3 = World(world, start)
            spent = 0.0
            for edge in route:
                label = edge.key.split(":")[1] if ":" in edge.key else ""
                act = next((Action(name="tap", target=e.idx) for e in w3.screen().elements
                            if e.label == label), None)
                if act is None:
                    break
                _scr, secs, _ok = w3.act(act)
                spent += secs
            done, _why = goal(w3.screen())
            lookup_rows.append({"ok": done, "steps": len(route), "seconds": round(spent, 3)})
        os.remove(gpath)

    def agg(picks):
        return {"tasks": len(picks),
                "ok": sum(1 for p in picks if p["ok"]),
                "steps_mean": round(sum(p["steps"] for p in picks) / max(1, len(picks)), 2),
                "seconds_mean": round(sum(p["seconds"] for p in picks) / max(1, len(picks)), 3),
                "backtracks_total": sum(p.get("backtracks", 0) for p in picks),
                "retries_total": sum(p.get("retries", 0) for p in picks)}

    return {"right_first": right_first,
            "linear": agg([r["linear"] for r in rows]),
            "search": agg([r["search"] for r in rows]),
            "lookup": agg(lookup_rows),
            "heuristic_quality_mean": round(
                sum(r["search"]["heuristic_quality"] for r in rows) / len(rows), 3),
            "backtrack_depths": [d for r in rows for d in r["search"]["backtrack_depths"]],
            "rows": rows}


def main():
    passes = [run_pass(1.0), run_pass(0.5), run_pass(0.0)]
    data = {
        "note": ("no model in this bench. The heuristic ranks the edge that is really on the "
                 "route first 100%, 50% and 0% of the time, to show the search does not depend "
                 "on a good model. Worlds have dead ends a straight line cannot escape. "
                 "Seconds are action time at 0.35 s a tap, not model time."),
        "action_seconds": ACTION_SECONDS,
        "passes": [{k: p[k] for k in ("right_first", "linear", "search", "lookup",
                                      "heuristic_quality_mean", "backtrack_depths")}
                   for p in passes],
        "rows": passes[1]["rows"],
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    for p in passes:
        print(f"right_first={p['right_first']:<4} linear ok {p['linear']['ok']}/{p['linear']['tasks']}"
              f" ({p['linear']['steps_mean']} steps)   search ok {p['search']['ok']}/{p['search']['tasks']}"
              f" ({p['search']['steps_mean']} steps, {p['search']['seconds_mean']} s, "
              f"{p['search']['backtracks_total']} backtracks)   lookup ok {p['lookup']['ok']}/"
              f"{p['lookup']['tasks']} ({p['lookup']['steps_mean']} steps)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
