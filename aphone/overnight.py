"""The night shift: practise on its own, and say in the morning what it learned.

A person learns a program by using it and forgetting; this does not forget. So the
hours when nobody is at the machine are worth something: the agent takes the map of
the apps it already knows, invents tasks that go from one known screen to another,
runs them against itself, and scores them with a check that cannot be argued with
(two screens are the same screen when their fingerprints are the same).

Three rules decide what a night is allowed to be:

- **it stops when it is told.** A wall-clock deadline, a stop file, and a
  `should_stop()` the caller can flip. The check is between drills, never inside
  one, so a stop leaves a consistent screen and a report that says where it got to.
- **it touches nothing that changes the world.** Every action is classified before
  it runs; anything that sends, deletes, pays or changes a permission is refused and
  written down. Typing is refused outright at night: what a model writes goes
  somewhere, and nobody is watching where.
- **it measures, it does not promise.** Capability per hour is drills passed over
  hours actually spent, plus the change in the pass rate between the first third of
  the night and the last. Both are computed from what happened.

The morning block is short on purpose. A night that produces a page nobody reads is
a night that taught nobody anything.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

from . import graph as graph_mod
from .curriculum import Drill, drills_from_graph, phrase, transitions
from .schema import Action
from .safety import classify

STOP_NAME = "overnight.stop"


@dataclass
class NightConfig:
    minutes: float = 480.0            # eight hours: a night, not a week
    round_size: int = 8
    max_rounds: int = 240
    max_drills: int = 400
    # the frozen certification stream: when set, each drill's draw probability is logged
    # with its rows, which is what condition 2 of the guarantee memo asks for
    stream: str = ""
    # when this is a FrozenStream, the night's drills are drawn from it instead of the
    # curriculum, because a certification stream's choices must not depend on the policy
    certify_stream: object = None
    max_steps: int = 6
    per_drill_seconds: float = 60.0
    seed: int = 0
    stop_file: str = ""
    allow_typing: bool = False        # off, and it should stay off
    version: str = ""                 # which build is practising, for the certificate
    # Cumulative per-category allowance for the whole night. Absent means zero, which
    # is the old behaviour; a sequence of individually legal sends can still empty an
    # account, so the count is per night, not per drill.
    budgets: dict = field(default_factory=dict)


def failed_goals(store, limit: int = 8) -> list[str]:
    """Where the history says the agent could not get to, most recent first.

    This is the point of recording the night: the next night should start with what
    the last one could not do, not with whatever the map happens to offer first.
    """
    if store is None:
        return []
    goals: list[str] = []
    try:
        rows = store.db.execute(
            "SELECT extra FROM events WHERE kind = 'drill' AND ok = 0 AND extra != '' "
            "ORDER BY ts DESC LIMIT 400")
        for row in rows:
            try:
                extra = json.loads(row["extra"])
            except (ValueError, TypeError):
                continue
            goal = str(extra.get("goal") or "")
            if goal and goal not in goals:
                goals.append(goal)
            if len(goals) >= limit:
                break
    except Exception:
        return []
    return goals


def drills_for_goals(graph, goals: list[str], limit: int = 8) -> list[Drill]:
    """Drills that end where a previous night failed, starting from a state the map knows."""
    out: list[Drill] = []
    starts = list(transitions(graph))
    for goal in goals:
        row = graph.states.get(goal) or {}
        for start in starts:
            if start == goal:
                continue
            try:
                route = graph.route(start, goal)
            except Exception:
                route = []
            if route:
                out.append(Drill(task=phrase(row.get("labels") or [], row.get("hint") or ""),
                                 start=start, goal=goal,
                                 goal_labels=list(row.get("labels") or [])))
                break
        if len(out) >= limit:
            break
    return out


@dataclass
class NightReport:
    started: float
    ended: float = 0.0
    drills: list[dict] = field(default_factory=list)
    refused: list[dict] = field(default_factory=list)
    states_before: int = 0
    states_after: int = 0
    stop_reason: str = ""
    rounds: int = 0
    retried: int = 0           # drills that re-ran something a previous night failed
    stream_stats: dict = field(default_factory=dict)   # what the frozen stream lost

    # ------------------------------------------------------------- numbers
    @property
    def hours(self) -> float:
        return max(1e-6, (self.ended or self.started) - self.started) / 3600.0

    @property
    def passed(self) -> int:
        return sum(1 for d in self.drills if d["ok"])

    @property
    def failed(self) -> int:
        return len(self.drills) - self.passed

    @property
    def rate(self) -> float:
        return self.passed / len(self.drills) if self.drills else 0.0

    @property
    def per_hour(self) -> float:
        return self.passed / self.hours

    @property
    def new_states(self) -> int:
        return max(0, self.states_after - self.states_before)

    def thirds(self) -> tuple[float, float]:
        """The pass rate at the start of the night and at the end of it.

        This is the honest form of "did it learn": the same drills, harder ones
        later (the failures come back first), so a rate that holds is progress and a
        rate that falls means the night ran out of easy things to practise.
        """
        if len(self.drills) < 3:
            return (self.rate, self.rate)
        third = max(1, len(self.drills) // 3)
        first = self.drills[:third]
        last = self.drills[-third:]
        return (sum(1 for d in first if d["ok"]) / len(first),
                sum(1 for d in last if d["ok"]) / len(last))

    def summary(self) -> str:
        """The morning block. Short, and only what was measured."""
        hours, minutes = divmod(int(round((self.ended or self.started) - self.started)), 3600)
        first, last = self.thirds()
        lines = [
            f"الليلة: {hours} ساعة و {minutes // 60} دقيقة، {len(self.drills)} تدريب، "
            f"نجح {self.passed} وفشل {self.failed} ({self.rate:.0%}).",
            f"القدرة في الساعة: {self.per_hour:.0f} تدريب ناجح.",
            f"أول الليل {first:.0%} · آخره {last:.0%}.",
            f"شاشات جديدة اتعلمتها: {self.new_states}.",
        ]
        if self.retried:
            lines.append(f"رجعت لـ {self.retried} حاجة فشلت قبل كده.")
        if self.refused:
            kinds = {}
            for r in self.refused:
                kinds[r["category"]] = kinds.get(r["category"], 0) + 1
            lines.append("وقفت عند " + "، ".join(f"{v} {k}" for k, v in kinds.items())
                         + " وما لمستهاش.")
        if self.stop_reason:
            lines.append("وقفت بدري: " + self.stop_reason)
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"started": self.started, "ended": self.ended, "hours": round(self.hours, 3),
                "drills": self.drills, "refused": self.refused,
                "stream_stats": self.stream_stats,
                "passed": self.passed, "failed": self.failed, "rate": round(self.rate, 3),
                "per_hour": round(self.per_hour, 1), "new_states": self.new_states,
                "thirds": [round(x, 3) for x in self.thirds()],
                "stop_reason": self.stop_reason, "rounds": self.rounds,
                "retried": self.retried,
                "states_before": self.states_before, "states_after": self.states_after}


class GuardedExecutor:
    """Wraps the device executor and refuses anything that changes the world.

    It reads the screen before each action because that is what the classifier
    needs: the same label means different things on different screens.
    """

    def __init__(self, inner, device, refused: list[dict], allow_typing: bool = False,
                 budgets: dict | None = None):
        self.inner = inner
        self.device = device
        self.refused = refused
        self.allow_typing = allow_typing
        self.budgets = dict(budgets or {})
        self.used: dict[str, int] = {}

    def replay(self, path, fp: str = ""):
        return self.inner.replay(path, fp)

    def __call__(self, action: Action):
        screen = self.device.screen()
        if action.name == "type" and not self.allow_typing:
            self.refused.append({"action": action.name, "label": action.label or "type",
                                 "category": "typing", "word": "",
                                 "why": "نص بيتكتب في مكان حد هيشوفه، ومحدش صاحي"})
            return screen, 0.0, False
        category, word = classify(action, screen)
        if category != "safe":
            allowed = int(self.budgets.get(category, 0))
            if allowed > self.used.get(category, 0):
                self.used[category] = self.used.get(category, 0) + 1
                return self.inner(action)
            self.refused.append({"action": action.name, "label": action.label or action.summary(),
                                 "category": category, "word": word,
                                 "budget": allowed,
                                 "used": self.used.get(category, 0),
                                 "why": ("حاجة بتغيّر حاجة تانية، والليل مش وقتها"
                                         if allowed == 0 else
                                         f"ميزانية الليل من «{category}» خلصت "
                                         f"({self.used.get(category, 0)} من {allowed})")})
            return screen, 0.0, False
        return self.inner(action)


def _one_drill(device, planner, graph, drill, cfg, refused, recorder=None, gate=None) -> dict:
    """Run one invented task and score it against the map, not against the model."""
    t0 = time.time()
    executor = GuardedExecutor(graph_mod.DeviceExecutor(device, back_limit=6), device,
                               refused, allow_typing=cfg.allow_typing,
                               budgets=cfg.budgets)
    if recorder is not None:
        from .history.live import RecordingExecutor
        executor = RecordingExecutor(
            executor, device, recorder, kind="overnight", predict=graph.predict,
            version=cfg.version,
            drill=({"stream": cfg.stream, "task": drill.task,
                    "propensity": getattr(drill, "propensity", None)}
                   if cfg.stream else None))
    executor.replay([], drill.start)
    before = graph_mod.fingerprint(device.screen())

    def goal(scr):
        return graph_mod.fingerprint(scr) == drill.goal, "وصلت للشاشة اللي فيها " + \
            "، ".join(drill.goal_labels[:2])

    def heuristic(task, scr, keys):
        act = planner.plan(task, scr, [])
        pick = graph_mod.action_key(act, scr)
        return ([pick] if pick in keys else []) + [k for k in keys if k != pick]

    try:
        res = graph_mod.Searcher(graph, executor, goal, heuristic,
                                 max_steps=cfg.max_steps, use_map=False,
                                 gate=gate).run(device.screen(), drill.task)
        ok = bool(getattr(res, "ok", False))
        steps = int(getattr(res, "steps", 0))
        note = str(getattr(res, "route_note", "") or getattr(res, "reason", ""))[:120]
    except Exception as exc:                     # a drill that crashes is a failed drill
        ok, steps, note = False, 0, f"{type(exc).__name__}: {exc}"
    return {"task": drill.task, "start": drill.start, "goal": drill.goal,
            "ok": ok, "steps": steps, "seconds": round(time.time() - t0, 3),
            "stuck_at": "" if ok else note, "from": before}


def run_night(device, planner, graph, cfg: NightConfig | None = None,
              should_stop=None, clock=time.time, recorder=None,
              log=None, gate=None) -> NightReport:
    """The whole night. Returns a report even when it was interrupted."""
    cfg = cfg or NightConfig()
    report = NightReport(started=clock(), states_before=len(graph.states))
    deadline = report.started + cfg.minutes * 60.0
    store = getattr(recorder, "store", None)
    stream = getattr(cfg, "certify_stream", None)
    if stream is not None and not cfg.stream:
        cfg.stream = stream.hash()
    if stream is not None:
        first_round = []          # a certification night does not practise its own failures
    else:
        first_round = drills_for_goals(graph, failed_goals(store, limit=cfg.round_size),
                                       limit=cfg.round_size)

    def stop_now() -> str:
        if cfg.stop_file and os.path.exists(cfg.stop_file):
            return "ملف الإيقاف موجود"
        if should_stop is not None and should_stop():
            return "حد طلب إيقاف"
        if clock() >= deadline:
            return "خلص الوقت"
        if len(report.drills) >= cfg.max_drills:
            return "خلص عدد التدريبات"
        return ""

    while not report.stop_reason:
        report.stop_reason = stop_now()
        if report.stop_reason:
            break
        if stream is not None:
            from .drill import drill_stream
            drills, stats = drill_stream(stream, graph, limit=cfg.round_size)
            for k, v in stats.items():
                if k in ("drawn", "attempts", "skipped", "unfiltered"):
                    report.stream_stats[k] = report.stream_stats.get(k, 0) + v
            if stats.get("attempts"):
                report.stream_stats["skip_rate"] = round(
                    report.stream_stats.get("skipped", 0)
                    / max(1, report.stream_stats.get("attempts", 1)), 4)
        elif report.rounds == 0 and first_round:
            drills, first_round = first_round, []
            report.retried = len(drills)
        else:
            drills = drills_from_graph(graph, limit=cfg.round_size,
                                       seed=cfg.seed + report.rounds)
        if not drills:
            report.stop_reason = ("التيار المجمّد مالوش تدريب الخريطة تعرفه" if stream is not None
                                  else "الخريطة مفيهاش حاجة جديدة أتمرن عليها")
            break
        report.rounds += 1
        ran = 0
        for drill in drills:
            if stop_now():
                report.stop_reason = stop_now()
                break
            row = _one_drill(device, planner, graph, drill, cfg, report.refused, recorder,
                             gate=gate)
            report.drills.append(row)
            ran += 1
            if recorder is not None:
                try:
                    screen = device.screen()
                    recorder.record(screen, Action(name="drill", label=drill.task[:60]),
                                    outcome=("وصل" if row["ok"] else row["stuck_at"]),
                                    ok=row["ok"], changed=True,
                                    extra={"start": drill.start, "goal": drill.goal,
                                           "steps": row["steps"], "kind": "overnight"})
                except Exception:
                    pass
            if log:
                log(f"  {'تم' if row['ok'] else 'لأ'}  {drill.task[:60]}  "
                    f"({row['steps']} خطوة، {row['seconds']} ث)")
            if row["seconds"] > cfg.per_drill_seconds:
                # one slow drill is not a reason to lose the night
                continue
        if ran == 0:
            report.stop_reason = report.stop_reason or "مفيش تدريب اشتغل"
            break

    report.ended = clock()
    report.states_after = len(graph.states)
    if not report.stop_reason:
        report.stop_reason = "خلص الوقت"
    return report


def write_report(report: NightReport, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report.to_dict(), fh, ensure_ascii=False, indent=2)
    return path


def read_report(path: str) -> NightReport | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return NightReport(started=data.get("started", 0.0), ended=data.get("ended", 0.0),
                       drills=data.get("drills", []), refused=data.get("refused", []),
                       states_before=data.get("states_before", 0),
                       states_after=data.get("states_after", 0),
                       stop_reason=data.get("stop_reason", ""),
                       rounds=data.get("rounds", 0))


def stop_file(root: str) -> str:
    return os.path.join(root, "state", STOP_NAME)


def ask_to_stop(root: str) -> str:
    """The way to stop a night without killing anything: touch this file."""
    path = stop_file(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
    return path


def clear_stop(root: str) -> None:
    try:
        os.remove(stop_file(root))
    except OSError:
        pass
