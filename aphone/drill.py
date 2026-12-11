"""The frozen drill stream: the tasks the bound is allowed to be about.

The guarantee memo's second condition is that the drills a version is certified on
come from a **frozen sampler with logged propensities**. Two things follow from that
wording, and both are about honesty rather than statistics:

*Frozen.* The stream is a pure function of (seed, weights). Same seed and same
weights means the same drills in the same order, on any machine, forever. A stream
that reshuffles itself between runs cannot be certified at all: the bound would be
about a distribution that no longer exists. The stream's hash goes into the version
key, so changing the sampler is changing the build, and no certificate inherits.

*Logged propensities.* Every drawn drill carries the probability it was drawn with.
That is what makes the sample auditable by someone who was not there: they can
recompute the stream from the seed, and they can see the weight each task had, so a
drift toward easy drills shows up as weights rather than as an unexplained good
error rate. A uniform stream would make this column constant, which is why it is
kept even when the weights are uniform - the column is the contract, not the value.
"""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Drill:
    """One drawn task and the probability it was drawn with."""

    app: str
    action: str
    propensity: float

    def as_dict(self) -> dict:
        return {"app": self.app, "action": self.action,
                "propensity": self.propensity}


class FrozenStream:
    """A categorical stream over (app, action) pairs, fixed by its seed and weights."""

    def __init__(self, apps: dict, actions: dict, seed: int = 1):
        if not apps or not actions:
            raise ValueError("the stream needs at least one app and one action")
        self.apps = {str(k): float(v) for k, v in apps.items() if float(v) > 0}
        self.actions = {str(k): float(v) for k, v in actions.items() if float(v) > 0}
        if not self.apps or not self.actions:
            raise ValueError("every weight is zero: the stream would be empty")
        self.seed = int(seed)
        self._pairs: list[tuple[str, str]] = []
        weights: list[float] = []
        total = sum(self.apps.values()) * sum(self.actions.values())
        for app, aw in self.apps.items():
            for action, bw in self.actions.items():
                self._pairs.append((app, action))
                weights.append((aw * bw) / total)
        self._weights = weights
        self._rng = random.Random(self.seed)

    def hash(self) -> str:
        """The stream's identity: the version key carries this, so a new stream is a new build."""
        raw = json.dumps({"seed": self.seed,
                          "apps": sorted(self.apps.items()),
                          "actions": sorted(self.actions.items())}, sort_keys=True)
        return "drill-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]

    def draw(self) -> Drill:
        pair = self._rng.choices(self._pairs, weights=self._weights, k=1)[0]
        i = self._pairs.index(pair)
        return Drill(app=pair[0], action=pair[1], propensity=round(self._weights[i], 6))

    def take(self, n: int) -> list[Drill]:
        return [self.draw() for _ in range(int(n))]

    def replay(self, n: int) -> list[Drill]:
        """The same stream from the start, without disturbing the live position."""
        other = FrozenStream(self.apps, self.actions, seed=self.seed)
        return other.take(n)


def drill_stream(stream: FrozenStream, graph, limit: int = 8,
                 seed: int | None = None) -> tuple[list, dict]:
    """Turn frozen draws into drills the map can actually ask for, and count the losses.

    A draw names an app and an action; a drill needs a start screen, a goal screen and
    words. So each draw is matched against the map's edges. A draw the map cannot serve
    is **skipped, and counted**: silently dropping it would make the stream a function of
    the current policy again, because the drills that survive are exactly the ones the
    map happens to know. The skip rate travels with the drills and belongs beside any
    certificate computed from them.

    A state with no package cannot be filtered by app at all, so it is counted as
    `unfiltered` rather than quietly treated as a match.
    """
    from .curriculum import Drill, phrase, transitions

    gmap = transitions(graph)
    rng = random.Random(stream.seed if seed is None else seed)
    out: list = []
    skipped = unfiltered = attempts = 0
    while len(out) < limit and attempts < max(20, limit * 20):
        attempts += 1
        drew = stream.draw()
        cands = []
        for src, dsts in gmap.items():
            for dst in dsts:
                row = graph.states.get(dst) or {}
                pkg = str(row.get("package") or "")
                if pkg and drew.app.lower() not in pkg.lower():
                    continue
                cands.append((src, dst, row, bool(pkg)))
        if not cands:
            skipped += 1
            continue
        src, dst, row, has_pkg = cands[rng.randrange(len(cands))]
        if not has_pkg:
            unfiltered += 1
        drill = Drill(task=phrase(row.get("labels") or [], row.get("hint") or ""),
                      start=src, goal=dst, goal_labels=list(row.get("labels") or []))
        drill.propensity = drew.propensity        # the weight it was drawn with
        drill.stream = stream.hash()              # which frozen stream drew it
        drill.app = drew.app
        out.append(drill)
    stats = {"drawn": len(out), "attempts": attempts, "skipped": skipped,
             "unfiltered": unfiltered,
             "skip_rate": round(skipped / attempts, 4) if attempts else 0.0}
    return out, stats


def propensity_check(drills: list[Drill], tol: float = 1e-6) -> dict:
    """Are the logged propensities a probability distribution, and does it match?

    This is the check a stranger runs: the propensities must be positive, and they must
    sum to one across the distinct tasks the stream can produce. A stream whose logged
    column sums to something else is either not the stream it claims or not logging what
    it drew.
    """
    if not drills:
        return {"ok": False, "why": "مفيش تدريبات", "sum": 0.0, "distinct": 0}
    seen: dict[tuple, float] = {}
    for d in drills:
        seen[(d.app, d.action)] = d.propensity
    total = sum(seen.values())
    positive = all(d.propensity > 0 for d in drills)
    ok = positive and abs(total - 1.0) <= tol * max(1, len(seen))
    return {"ok": ok, "sum": round(total, 8), "distinct": len(seen),
            "positive": positive,
            "why": ("الاحتمالات سليمة" if ok else
                    "الاحتمالات مش بتجمع لواحد أو فيها صفر")}


# The stream a certification run uses unless it is told otherwise. Its hash is the
# drill component of the version key, so swapping this stream is a new build.
DEFAULT = FrozenStream(
    {"chrome": 3, "settings": 2, "messages": 2, "contacts": 1},
    {"tap": 5, "type": 3, "send": 1, "delete": 1, "call": 1},
    seed=1,
)
