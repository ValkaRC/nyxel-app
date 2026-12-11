"""The task as a search over screen states, with a memory that survives runs.

A node is a screen state, named by a fingerprint of what is on it: the app, and
the content of the tree (class, label, editable, enabled, checked). Not a
screenshot hash, which changes when the clock ticks, and not coordinates, which
change when a window moves.

An edge is an action that was seen to take one state to another. Its cost is
what that action actually took, plus what its failures have cost so far, so an
action that usually fails gets expensive by itself instead of being trusted.

The model is only a heuristic here: it says which outgoing edge looks closest to
the goal. It does not have to be right. The search corrects it, a dead end costs
one backtrack instead of a restart, and the graph is written to disk so the second
run of the same task is a path lookup rather than a search.
"""
from __future__ import annotations

import hashlib
import json
import os
import dataclasses
import time
import uuid
from dataclasses import dataclass, field

from .match import normalize_label
from .schema import Action, Screen

VERSION = 2
UNIFORM_COST = 1.0          # what an edge costs before anything has been measured
FAIL_WEIGHT = 3.0           # a failed attempt counts as this many successes
MAX_BRANCH = 6              # how many outgoing edges are considered from one state


def fingerprint(screen: Screen) -> str:
    """A stable name for a screen state: content, not geometry."""
    parts = [f"app:{normalize_label(screen.package or screen.activity or '')}"]
    rows = []
    for el in screen.elements:
        if not (el.label or el.resource_id or el.editable):
            continue
        rows.append("|".join((
            el.class_name or "",
            normalize_label(el.label or el.resource_id or ""),
            "e" if el.editable else "",
            "c" if el.clickable else "",
            "x" if not el.enabled else "",
            "v" if el.checked else "",
        )))
    parts.extend(sorted(rows))
    blob = "\n".join(parts).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()[:16]


def _labels(screen: Screen) -> list[str]:
    """A few words from a screen, for naming the state later."""
    return [e.label for e in screen.elements if e.label][:6]


def task_key(task: str) -> str:
    """The name a task is remembered under: folded, so two spellings are one task."""
    return normalize_label(task or "")[:120]


def _element_identity(el) -> tuple[str, str, str]:
    """What an element is, as three strings: its words, its id, its class.

    The id and the class are in the key because a screen can carry two controls with
    the same words - "إرسال" on a chat and "إرسال" in a dialog - and a key that only
    says "إرسال" cannot tell them apart. The words come first so a key stays readable.
    """
    if el is None:
        return ("", "", "")
    rid = (el.resource_id or "").rsplit("/", 1)[-1]
    return (normalize_label(el.label or ""), normalize_label(rid),
            normalize_label(el.class_name.rsplit(".", 1)[-1]))


def action_key(action: Action, screen: Screen) -> str:
    """What an action means on this screen, without the index it happened to have.

    Format: `name:label#resource#class:text`. Every part is folded, so the same
    control on a re-drawn screen produces the same key.
    """
    label, rid, cls = _element_identity(
        screen.get(action.target) if action.target is not None else None)
    ident = "#".join(x for x in (label, rid, cls) if x) or ""
    text = (action.text or "")[:80]
    return f"{action.name}:{ident}:{text}"


def action_from_key(screen: Screen, key: str) -> Action | None:
    """The action on this screen that a remembered key names, or nothing.

    A key says what an action meant, not which index it had, so it has to be
    resolved against the screen in front of us. When nothing here answers to the
    key, the map is out of date for this screen and the caller abstains.
    """
    name, _sep, rest = key.partition(":")
    if name == "back":
        return Action(name="back")
    if name == "type":
        parts = key.split(":", 2)
        text = parts[2] if len(parts) > 2 else ""
        focused = [e for e in screen.elements if e.editable and e.focused]
        if not focused:
            return None
        return Action(name="type", target=focused[0].idx, text=text)
    if name == "tap":
        wanted = key.split(":", 2)[1] if key.count(":") >= 2 else ""
        hits = []
        for el in screen.elements:
            if not el.clickable or not el.enabled:
                continue
            if not (el.label or el.resource_id or el.class_name):
                continue
            cand = Action(name="tap", target=el.idx,
                          label=(el.label or el.resource_id or el.class_name))
            if action_key(cand, screen) == key:
                hits.append(cand)
        if len(hits) == 1:
            return hits[0]
        if not hits:
            # the exact identity is gone; the words alone may still name one control
            label = wanted.split("#", 1)[0]
            if not label:
                return None
            loose = [e for e in screen.elements
                     if e.clickable and e.enabled and normalize_label(e.label or "") == label]
            if len(loose) == 1:
                return Action(name="tap", target=loose[0].idx,
                              label=(loose[0].label or loose[0].resource_id))
        # two controls answer to the same name: abstain. A wrong tap is worse than
        # no route, and this is the case where a label-only key used to guess.
        return None
    return None


@dataclass
class Edge:
    src: str
    key: str
    dst: str = ""
    seconds: float = UNIFORM_COST
    tries: int = 0
    fails: int = 0
    last_seen: float = field(default_factory=time.time)
    # who saw this edge work, and where: [{ts, device, app, ok}]. A single clean run
    # is the weakest kind of evidence there is, not the strongest, so an edge has to
    # be able to say how many independent witnesses stand behind it.
    evidence: list = field(default_factory=list)

    def witnesses(self) -> int:
        """Distinct (device, app) pairs that saw this edge succeed."""
        return len({(e.get("device", ""), e.get("app", "")) for e in self.evidence
                    if e.get("ok")})

    def grade(self) -> str:
        """The weakest link in what is known about this edge.

        - `unproven`: nobody has seen it work
        - `contradicted`: it failed after the last time it worked
        - `single`: one independent witness, however clean the run was
        - `corroborated`: at least two independent witnesses
        """
        if not any(e.get("ok") for e in self.evidence):
            return "unproven"
        last_ok = max((i for i, e in enumerate(self.evidence) if e.get("ok")), default=-1)
        if any(not e.get("ok") for e in self.evidence[last_ok + 1:]):
            return "contradicted"
        return "corroborated" if self.witnesses() >= 2 else "single"

    @property
    def cost(self) -> float:
        """Measured time, with failures charged as if they were paid twice over."""
        fail_rate = (self.fails / self.tries) if self.tries else 0.0
        return round(self.seconds * (1.0 + FAIL_WEIGHT * fail_rate), 4)

    def to_json(self) -> dict:
        return {"src": self.src, "key": self.key, "dst": self.dst,
                "seconds": round(self.seconds, 4), "tries": self.tries,
                "fails": self.fails, "last_seen": round(self.last_seen, 3),
                "evidence": self.evidence, "grade": self.grade()}


class Graph:
    """States, the edges between them, and the cheapest way round a failure."""

    def __init__(self, path: str = ""):
        self.path = path
        self.edges: dict[tuple[str, str], Edge] = {}
        self.states: dict[str, dict] = {}
        self.lookups = 0
        self.abstained = 0
        # which build of each app the map was learned on, and which state finished
        # which task. Both are what let a second run be a walk instead of a search.
        self.apps: dict[str, dict] = {}
        self.tasks: dict[str, str] = {}
        self.legacy = False
        self._load()

    # ---------------------------------------------------------------- storage
    def _load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            return
        version = raw.get("version")
        if version not in (1, VERSION):
            return
        self.legacy = version == 1
        known = {f.name for f in dataclasses.fields(Edge)}
        for row in raw.get("edges") or []:
            row = {k: v for k, v in row.items() if k in known}   # `grade` is derived, not stored
            try:
                e = Edge(**row)
            except TypeError:
                continue
            e.evidence = list(row.get("evidence") or [])
            self.edges[(e.src, e.key)] = e
        self.states = raw.get("states") or {}
        if version >= 2:
            self.apps = raw.get("apps") or {}
            self.tasks = raw.get("tasks") or {}

    def save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": VERSION,
                       "edges": [e.to_json() for e in self.edges.values()],
                       "states": self.states,
                       "apps": self.apps,
                       "tasks": self.tasks}, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # ---------------------------------------------------------------- learning
    def see(self, fp: str, hint: str = "", labels: list | None = None) -> None:
        row = self.states.setdefault(fp, {"visits": 0, "hint": ""})
        row["visits"] += 1
        if hint:
            row["hint"] = hint[:120]
        if labels:
            # what is on the screen, so a state can be asked for in its own words
            row["labels"] = [str(x)[:40] for x in labels if x][:6]

    def set_context(self, device: str = "", app: str = "", version: str = "",
                    run: str = "") -> None:
        """Who is walking the map right now, so an edge can say who saw it work, on which
        build of the app, in which run."""
        self.context = (device, app, version, run)

    def record(self, src: str, key: str, dst: str, seconds: float, ok: bool = True) -> Edge:
        e = self.edges.get((src, key))
        if e is None:
            e = Edge(src=src, key=key)
            self.edges[(src, key)] = e
        device, app, version, run = getattr(self, "context", ("", "", "", ""))
        e.evidence.append({"ts": round(time.time(), 3), "device": device, "app": app,
                           "version": version, "run": run, "ok": bool(ok)})
        if len(e.evidence) > 8:
            # a capped list must not forget that a second machine ever saw this work:
            # keep the recent tail, and one success per distinct witness from further back
            keep = e.evidence[-8:]
            seen = {(x.get("device", ""), x.get("app", "")) for x in keep if x.get("ok")}
            for x in e.evidence[:-8]:
                pair = (x.get("device", ""), x.get("app", ""))
                if x.get("ok") and pair not in seen:
                    keep.insert(0, x)
                    seen.add(pair)
            e.evidence = keep[-12:]
        e.tries += 1
        if ok and dst:
            e.dst = dst
            # a running mean, so one slow run does not rewrite the price
            e.seconds = round((e.seconds * (e.tries - 1) + seconds) / e.tries, 4)
        else:
            e.fails += 1
        e.last_seen = time.time()
        return e

    def predict(self, screen: Screen, action) -> str:
        """Where the map says this action lands, or "" when it has never seen it.

        This is the number the whole planning question hangs on: if it is wrong often,
        a deeper plan is a longer chain of wrong steps.
        """
        e = self.edges.get((fingerprint(screen), action_key(action, screen)))
        return e.dst if e and e.dst else ""

    def out(self, fp: str) -> list[Edge]:
        """Edges leaving this state, cheapest first."""
        rows = [e for (src, _k), e in self.edges.items() if src == fp and e.dst]
        rows.sort(key=lambda e: e.cost)
        return rows

    def known(self, fp: str) -> bool:
        return any(src == fp for (src, _k) in self.edges) or fp in self.states

    # ------------------------------------------------------------ app identity
    def gate(self, screen: Screen) -> tuple[bool, str]:
        """May a remembered route be walked on this screen, and why not if not?

        A map learned on one build of an app is not evidence about the next build.
        A control that moved, was renamed, or now does something else turns a
        remembered path into a confident wrong tap, which is the worst thing this
        program can do. So the map is used only when the screen names the same app
        and the same version the map was learned on. Anything else abstains, and
        abstaining costs one search, not a wrong action.
        """
        pkg = screen.package or screen.activity or ""
        ver = getattr(screen, "app_version", "") or ""
        if not pkg:
            return False, "this screen does not name its app"
        row = self.apps.get(pkg)
        if row is None:
            return False, f"no map for {pkg} yet"
        known = str(row.get("version") or "")
        if not known:
            return False, f"the map for {pkg} was learned before versions were recorded"
        if not ver:
            return False, f"{pkg} did not report its version, so its map cannot be trusted"
        if normalize_label(ver) != normalize_label(known):
            return False, f"{pkg} changed version: the map is for {known}, this is {ver}"
        return True, f"{pkg} {ver}"

    def confirm_app(self, screen: Screen) -> None:
        """Record the build a map was learned on, after a run that worked."""
        pkg = screen.package or screen.activity or ""
        ver = getattr(screen, "app_version", "") or ""
        if not pkg or not ver:
            return
        self.apps[pkg] = {"version": ver, "seen": round(time.time(), 3)}

    def remember_task(self, task: str, goal_fp: str) -> None:
        """Remember which state finished this task, so the next run can walk to it."""
        if task and goal_fp:
            self.tasks[task_key(task)] = goal_fp

    def route_checked(self, screen: Screen, goal: str) -> tuple[list[Edge], bool, str]:
        """A route from this screen, but only if the map is trusted for this build."""
        ok, why = self.gate(screen)
        if not ok:
            self.abstained += 1
            return [], False, why
        return self.route(fingerprint(screen), goal), True, why

    # ----------------------------------------------------------------- lookup
    def route(self, start: str, goal: str, limit: int = 40) -> list[Edge]:
        """The cheapest remembered route from one state to another, if there is one."""
        if start == goal:
            return []
        best: dict[str, float] = {start: 0.0}
        prev: dict[str, Edge] = {}
        frontier = [(0.0, start)]
        seen = set()
        while frontier:
            frontier.sort(key=lambda x: x[0])
            cost, node = frontier.pop(0)
            if node in seen:
                continue
            seen.add(node)
            if node == goal:
                route = []
                while node in prev:
                    e = prev[node]
                    route.append(e)
                    node = e.src
                return list(reversed(route))
            if len(seen) > limit:
                break
            for e in self.out(node):
                if e.dst in seen:
                    continue
                nc = cost + e.cost
                if nc < best.get(e.dst, 1e9):
                    best[e.dst] = nc
                    prev[e.dst] = e
                    frontier.append((nc, e.dst))
        return []


# --------------------------------------------------------------------- search
@dataclass
class Node:
    """A state on the frontier: how we got here, and what it cost."""
    fp: str
    screen: Screen
    path: list = field(default_factory=list)     # [(fp, key, Action)]
    cost: float = 0.0
    depth: int = 0


@dataclass
class SearchResult:
    ok: bool
    steps: int = 0
    seconds: float = 0.0
    backtracks: int = 0
    backtrack_depths: list = field(default_factory=list)
    replays: int = 0
    replay_seconds: float = 0.0
    action_seconds: float = 0.0        # time the actions themselves took
    heuristic_calls: int = 0
    heuristic_first_hit: int = 0
    gated: int = 0             # states where the calibrated gate chose, so the model was not asked
    gate_note: str = ""        # what the gate said, when it said anything
    route_hits: int = 0        # runs answered by walking the map, no model call
    route_steps: int = 0       # steps walked on the last attempt
    route_note: str = ""       # why the map was not used, when it was not
    ranks: list = field(default_factory=list)      # (state, the key the model put first)
    reason: str = ""
    path: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "steps": self.steps, "seconds": round(self.seconds, 3),
                "action_seconds": round(self.action_seconds, 3),
                "backtracks": self.backtracks, "backtrack_depths": self.backtrack_depths,
                "replays": self.replays, "replay_seconds": round(self.replay_seconds, 3),
                "heuristic_calls": self.heuristic_calls,
                "heuristic_first_hit": self.heuristic_first_hit,
                "gated": self.gated, "gate_note": self.gate_note,
                "heuristic_quality": (round(self.heuristic_first_hit / self.heuristic_calls, 3)
                                      if self.heuristic_calls else 0.0),
                "route_hits": self.route_hits, "route_steps": self.route_steps,
                "route_note": self.route_note,
                "reason": self.reason, "path": list(self.path)}


def candidates(screen: Screen, limit: int = 12) -> list[Action]:
    """The actions worth considering on a state, without asking a model.

    Small on purpose: the model's job is to rank these, not to invent them, and a
    shortlist that is already sane is what makes a 1.7B model usable at all.
    """
    out: list[Action] = []
    for el in screen.elements:
        if not el.clickable or not el.enabled:
            continue
        label = el.label or el.resource_id
        if not label:
            continue
        out.append(Action(name="tap", target=el.idx, label=label, reason="candidate"))
        if len(out) >= limit:
            break
    focused = [e for e in screen.elements if e.editable and e.focused]
    if focused:
        out.append(Action(name="type", target=focused[0].idx, reason="candidate"))
    return out


class Searcher:
    """Best-first over states, with the model as a heuristic and no restart on failure.

    `executor(action)` runs one action from the live screen and returns
    (new_screen, seconds, ok). `goal(screen)` returns (done, why) — the same
    verification predicate the linear loop uses, so a search cannot claim a
    success the screen does not show. `heuristic(task, screen, keys)` ranks the
    outgoing edges; it may return anything, including nothing.
    """

    def __init__(self, graph: Graph, executor, goal, heuristic=None,
                 max_steps: int = 30, max_backtracks: int = 8, h_weight: float = 1.5,
                 use_map: bool = True, gate=None):
        # The gate, when it is calibrated, decides on states the map already knows:
        # it says execute and the model is not called at all. Uncalibrated it says
        # ask, and this is exactly the search it was before.
        self.gate = gate
        self.graph = graph
        self.use_map = use_map
        self.executor = executor
        self.goal = goal
        self.heuristic = heuristic
        self.max_steps = max_steps
        self.max_backtracks = max_backtracks
        self.h_weight = h_weight

    def _rank(self, task: str, node: Node, actions: list[Action], res: SearchResult) -> list[Action]:
        if not actions:
            return actions
        if self.heuristic is None:
            return actions
        keys = [action_key(a, node.screen) for a in actions]
        try:
            order = self.heuristic(task, node.screen, keys) or []
        except Exception:
            order = []
        res.heuristic_calls += 1
        if order:
            wanted = {k: i for i, k in enumerate(order)}
            ranked = sorted(actions, key=lambda a: wanted.get(action_key(a, node.screen), 99))
            top = action_key(ranked[0], node.screen)
            res.ranks.append((node.fp, top))
            return ranked
        return actions

    def run(self, start: Screen, task: str) -> SearchResult:
        t0 = time.perf_counter()
        res = SearchResult(ok=False)
        if self.use_map:
            start, walked = self._replay_map(start, task, res)
            if walked:
                res.seconds = time.perf_counter() - t0
                return res
        start_fp = fingerprint(start)
        # who is walking, so every edge it writes can say who saw it work
        kind = getattr(getattr(self.executor, "device", None), "kind", "") or ""
        # a run id, so the evidence can say which walk a witness came from
        self.graph.set_context(kind, start.package or "", run=uuid.uuid4().hex[:8])
        self.graph.see(start_fp, task, _labels(start))
        root = Node(fp=start_fp, screen=start)
        visited: set[str] = {start_fp}
        live = root
        # the frontier holds *options*, not states: an action from a state that is
        # already understood. Trying one costs a walk back to its state first.
        options: list[tuple[float, Node, Action]] = []
        self._spread(root, task, options, res, visited)

        while options and res.steps < self.max_steps:
            options.sort(key=lambda o: o[0])
            priority, node, action = options.pop(0)
            if node.fp in visited and node is not live:
                # a state we already walked past: getting back costs a replay
                back = max(0, len(live.path) - len(node.path))
                res.backtracks += 1
                res.backtrack_depths.append(back)
                res.replays += 1
                try:
                    scr, secs, ok = self.executor.replay(node.path, node.fp)
                except AttributeError:
                    # the executor cannot be put back where it was: that is a bug in
                    # the caller, not a dead end, and it must not read as "no route"
                    res.reason = "the executor cannot replay a path"
                    break
                except Exception as exc:
                    res.reason = f"replay failed: {type(exc).__name__}: {exc}"
                    break
                res.replay_seconds += secs
                if not ok:
                    continue
                node = Node(fp=node.fp, screen=scr, path=node.path, cost=node.cost,
                            depth=node.depth)
                live = node
            if action.label is None and action.name != "type":
                continue
            key = action_key(action, node.screen)
            try:
                screen2, secs, ok = self.executor(action)
            except Exception as exc:
                self.graph.record(node.fp, key, "", 0.0, ok=False)
                res.reason = f"action failed: {type(exc).__name__}"
                continue
            res.steps += 1
            res.seconds += secs
            res.action_seconds += secs
            if not ok or screen2 is None:
                self.graph.record(node.fp, key, "", secs, ok=False)
                continue
            fp2 = fingerprint(screen2)
            edge = self.graph.record(node.fp, key, fp2, secs, ok=True)
            self.graph.see(fp2, task, _labels(screen2))
            child = Node(fp=fp2, screen=screen2, path=node.path + [(node.fp, key, action)],
                         cost=node.cost + edge.cost, depth=node.depth + 1)
            live = child
            done, why = self.goal(screen2)
            if done:
                res.ok = True
                res.reason = why
                res.seconds = time.perf_counter() - t0
                res.path = [k for _f, k, _a in child.path]
                self.graph.remember_task(task, fp2)
                self.graph.confirm_app(screen2)
                # ranking quality: was the model's first choice on the path that worked?
                walked = set(res.path)
                res.heuristic_first_hit = sum(1 for _fp, top in res.ranks if top in walked)
                self.graph.save()
                return res
            if fp2 in visited:
                continue
            visited.add(fp2)
            self._spread(child, task, options, res, visited)

        res.reason = res.reason or ("ran out of steps" if res.steps >= self.max_steps
                                    else "no route left")
        res.seconds = time.perf_counter() - t0
        self.graph.save()
        return res

    def _replay_map(self, start: Screen, task: str, res: SearchResult) -> tuple[Screen, bool]:
        """Walk a task that has been done before on this build of this app.

        Returns the screen the device is actually on - which is where the search
        must start if the walk was abandoned half way - and whether the goal was
        proved. Every step is checked against the state the map says it leads to,
        so a map that no longer fits the app stops the walk at the first step that
        does not land, instead of carrying on and calling it done.
        """
        goal_fp = self.graph.tasks.get(task_key(task))
        if not goal_fp:
            res.route_note = "this task has not been done before on this machine"
            return start, False
        edges, trusted, why = self.graph.route_checked(start, goal_fp)
        if not trusted:
            res.route_note = f"abstained: {why}"
            return start, False
        if not edges:
            res.route_note = "no remembered path from this screen to the one that finished the task"
            return start, False
        screen = start
        for e in edges:
            act = action_from_key(screen, e.key)
            if act is None:
                res.route_note = f"this screen no longer offers {e.key}"
                return screen, False
            try:
                screen2, _secs, ok = self.executor(act)
            except Exception as exc:
                res.route_note = f"a remembered step raised {type(exc).__name__}"
                return screen, False
            res.route_steps += 1
            if not ok or screen2 is None:
                res.route_note = "a remembered step did not take"
                return screen, False
            if fingerprint(screen2) != e.dst:
                res.route_note = "a remembered step landed somewhere else"
                return screen2, False
            screen = screen2
        done, why2 = self.goal(screen)
        if not done:
            res.route_note = "the path was walked but the goal is not on the screen"
            return screen, False
        res.ok = True
        res.route_hits += 1
        res.reason = f"{why2} (walked from the map, no model call)"
        res.path = [e.key for e in edges]
        return screen, True

    def _score(self, node: Node, action: Action) -> float | None:
        key = action_key(action, node.screen)
        e = self.graph.edges.get((node.fp, key))
        if e is None or not e.dst or not e.tries:
            return None
        return (e.tries - e.fails + 1) / (e.tries + 2)

    def _gated(self, node: Node, actions: list[Action], res: SearchResult):
        """The action the gate is willing to run without the model, or None."""
        if self.gate is None or not actions:
            return None
        scored = [(self._score(node, a), a) for a in actions]
        scored = [(sc, a) for sc, a in scored if sc is not None]
        if not scored:
            return None
        scored.sort(key=lambda pair: pair[0], reverse=True)
        best_score, best = scored[0]
        # the action class is the safety category the policy already computes, and the
        # edge's grade is what the testimony machinery made of it: both go to the gate
        # so a thin irreversible group asks instead of borrowing, and an irreversible
        # step with one witness is not taken on that witness alone
        try:
            from .safety import classify
            action_class, _why = classify(best, node.screen)
        except Exception:
            action_class = ""
        edge = self.graph.edges.get((node.fp, action_key(best, node.screen)))
        decision = self.gate.decide(best_score, app=getattr(node.screen, "package", ""),
                                    action_class=action_class,
                                    grade=edge.grade() if edge is not None else "")
        res.gate_note = decision.reason
        if decision.verdict != "execute":
            return None
        res.gated += 1
        return [best] + [a for a in actions if a is not best]

    def _spread(self, node: Node, task: str, options: list, res: SearchResult,
                visited: set) -> None:
        """Put this state's candidate actions on the frontier, ranked by the model."""
        actions = [a for a in candidates(node.screen)]
        actions = [a for a in actions if a.name != "type" or a.target is not None]
        gated = self._gated(node, actions, res)
        if gated is not None:
            actions = gated          # the gate decided, so the model is not asked
        else:
            actions = self._rank(task, node, actions, res)
        for i, action in enumerate(actions):
            # the model's order becomes a price: first choice cheapest, last dearest
            rank_cost = self.h_weight * (i / max(1, len(actions) - 1)) if len(actions) > 1 else 0.0
            options.append((node.cost + rank_cost + 0.001, node, action))


class DeviceExecutor:
    """Runs search actions on a real device, and can walk back to a known state.

    Going back is the part a search needs and a straight line never did. A screen
    is restored by pressing back until its fingerprint is the one we want, which is
    what a person would do, and it is bounded so a wrong turn cannot loop.
    """

    def __init__(self, device, message: str = "", back_limit: int = 6):
        self.device = device
        self.message = message
        self.back_limit = back_limit
        self.steps = 0
        self.backs = 0

    def __call__(self, action: Action):
        t0 = time.perf_counter()
        screen = self.device.screen()
        try:
            if action.name == "tap" and action.target is not None:
                el = screen.get(action.target)
                if el is None or el.bounds is None:
                    return screen, 0.0, False
                self.device.tap(*el.bounds.center)
            elif action.name == "type":
                self.device.type_text(action.text or self.message)
            elif action.name == "back":
                self.device.back()
            else:
                return screen, 0.0, False
        except Exception:
            return screen, time.perf_counter() - t0, False
        self.steps += 1
        return self.device.screen(), time.perf_counter() - t0, True

    def replay(self, path, fp: str = ""):
        if not fp:
            return self.device.screen(), 0.0, False
        t0 = time.perf_counter()
        for _ in range(self.back_limit):
            if fingerprint(self.device.screen()) == fp:
                return self.device.screen(), time.perf_counter() - t0, True
            self.device.back()
            self.backs += 1
        return self.device.screen(), time.perf_counter() - t0, False


def run_search(device, task: str, goal, planner, graph_path: str = "",
               max_steps: int = 12, message: str = "", h_weight: float = 1.5,
               recorder=None, version: str = ""):
    """The search, wired to a device and the model, in one call.

    With a recorder, every step is written with the map's own prediction next to what
    happened, which is what makes p measurable from real use rather than argued about.
    """
    graph = Graph(graph_path)
    executor = DeviceExecutor(device, message=message)
    if recorder is not None:
        from .history.live import RecordingExecutor
        executor = RecordingExecutor(executor, device, recorder, kind="search",
                                     predict=graph.predict, version=version)

    def heuristic(t: str, screen: Screen, keys: list) -> list:
        act = planner.plan(t, screen, [])
        pick = action_key(act, screen)
        return ([pick] if pick in keys else []) + [k for k in keys if k != pick]

    return Searcher(graph, executor, lambda scr: goal.check(scr), heuristic,
                    max_steps=max_steps, h_weight=h_weight).run(device.screen(), task)
