"""Practice the agent sets itself, from the states it can already reach.

The map says which screens exist and which action led from one to the next. That
is enough to invent tasks: any screen the agent has been on is somewhere it can
be asked to get back to. So nobody has to write the drills. A drill picks a start
and a goal out of the map, phrases the goal from what is on that screen, and runs
the search with the map switched off, so what is measured is whether the agent can
work the screen out rather than whether it remembers.

A drill that fails is not a mystery. It names the screen the agent got stuck on,
and that drill goes to the front of the next round. That is the whole curriculum:
practice what you cannot do, not what you can.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field


@dataclass
class Drill:
    """One task the agent set itself: get from this screen to that one."""

    task: str
    start: str
    goal: str
    goal_labels: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"task": self.task, "start": self.start, "goal": self.goal,
                "goal_labels": list(self.goal_labels)}


def phrase(labels: list[str], hint: str = "") -> str:
    """How a drill asks for a screen: the task that first reached it, or its own words."""
    if hint:
        return hint[:120]
    words = [w for w in labels if w][:3]
    if not words:
        return "روح لشاشة تانية"
    return "روح للشاشة اللي فيها: " + "، ".join(words)


def transitions(graph) -> dict[str, list[str]]:
    """Which states one remembered action away from each state."""
    out: dict[str, list[str]] = {}
    for (_src, _key), edge in graph.edges.items():
        if edge.dst:
            out.setdefault(edge.src, [])
            if edge.dst not in out[edge.src]:
                out[edge.src].append(edge.dst)
    return out


def drills_from_graph(graph, limit: int = 8, min_steps: int = 1, max_steps: int = 4,
                      seed: int = 0) -> list[Drill]:
    """Pairs of states the map says are connected, as tasks worth practising.

    Short pairs first: a one-step drill tests one decision, which is the thing a
    small model gets wrong. The random seed makes a round reproducible.
    """
    graph_map = transitions(graph)
    if not graph_map:
        return []
    rng = random.Random(seed)
    starts = sorted(graph_map)
    rng.shuffle(starts)
    found: list[Drill] = []
    seen: set[tuple[str, str]] = set()
    for depth in range(max(1, min_steps), max(1, max_steps) + 1):
        for start in starts:
            # breadth-first from this start, so the drill knows how far it is asking
            frontier = [(start, 0)]
            visited = {start}
            while frontier and len(found) < limit:
                node, dist = frontier.pop(0)
                if dist >= depth:
                    continue
                for nxt in graph_map.get(node, []):
                    if nxt in visited:
                        continue
                    visited.add(nxt)
                    if dist + 1 == depth and (start, nxt) not in seen:
                        seen.add((start, nxt))
                        row = graph.states.get(nxt) or {}
                        found.append(Drill(
                            task=phrase(row.get("labels") or [], row.get("hint") or ""),
                            start=start, goal=nxt,
                            goal_labels=list(row.get("labels") or [])))
                        if len(found) >= limit:
                            break
                    frontier.append((nxt, dist + 1))
            if len(found) >= limit:
                break
        if len(found) >= limit:
            break
    return found[:limit]


def practice(drills: list[Drill], run_drill) -> list[dict]:
    """Run each drill and record what happened, including where it got stuck."""
    rows = []
    for d in drills:
        res = run_drill(d)
        note = getattr(res, "route_note", "") or getattr(res, "reason", "")
        rows.append({"task": d.task, "start": d.start, "goal": d.goal,
                     "ok": bool(getattr(res, "ok", False)),
                     "steps": int(getattr(res, "steps", 0)),
                     "seconds": round(float(getattr(res, "seconds", 0.0)), 3),
                     "stuck_at": "" if getattr(res, "ok", False) else str(note)[:120]})
    return rows


def score(rows: list[dict]) -> dict:
    n = len(rows)
    passed = sum(1 for r in rows if r["ok"])
    return {"drills": n, "passed": passed, "failed": n - passed,
            "rate": round(passed / n, 3) if n else 0.0,
            "steps": sum(int(r.get("steps", 0)) for r in rows)}


def next_round(rows: list[dict], drills: list[Drill], limit: int = 8) -> list[Drill]:
    """The drills that failed come first, then the ones never tried."""
    failed_tasks = {r["task"] for r in rows if not r["ok"]}
    tried = {r["task"] for r in rows}
    failed = [d for d in drills if d.task in failed_tasks]
    untried = [d for d in drills if d.task not in tried]
    return (failed + untried)[:limit]
