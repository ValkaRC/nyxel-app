"""The agent loop: observe -> plan -> validate -> act -> verify.

Every step is recorded with the exact screen the model saw, the action it
chose, and where the tap landed, so the trace can be replayed or filmed.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

from .executor import execute, validate
from . import scene as scene_mod
from . import verify as verify_mod
from .schema import Action, Screen, Step
from .uia import parse_uiautomator_xml


@dataclass
class RunResult:
    task: str
    success: bool
    steps: list[Step] = field(default_factory=list)
    reason: str = ""
    seconds: float = 0.0
    model_calls: int = 0

    def trace(self) -> list[dict]:
        return [s.to_dict() for s in self.steps]


def _caption_of(action) -> str:
    """What the window writes on the row: the action, in his language when it has one."""
    for name in ("caption", "label", "summary"):
        value = getattr(action, name, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    if callable(getattr(action, "summary", None)):
        try:
            return str(action.summary()).strip() or "خطوة"
        except Exception:                                # noqa: BLE001
            return "خطوة"
    return str(getattr(action, "name", "") or "خطوة")


class Agent:
    def __init__(self, planner, device, task: str, out_dir: str, max_steps: int = 14,
                 settle: float = 0.0, verbose: bool = True, message: str = "", guard=None,
                 goal=None, contact: str = "", recorder=None, on_event=None):
        # The window draws each step as it happens, so it hands in a callback. It was
        # passing on_event to a constructor that had no such parameter, and every screen
        # task died with a TypeError before the first step: the red bar in his window.
        self.on_event = on_event
        self.planner = planner
        self.device = device
        self.task = task
        from .intent import said_text
        self.message = message or said_text(task)
        self.guard = guard
        self.goal = goal
        self.contact = contact or (getattr(goal, "contact", "") if goal else "")
        # The history recorder, when there is one. It is optional on purpose: a
        # run on a machine with no history is still a run.
        self.recorder = recorder
        self.out_dir = out_dir
        self.max_steps = max_steps
        self.settle = settle
        self.verbose = verbose
        self.steps_dir = os.path.join(out_dir, "steps")
        os.makedirs(self.steps_dir, exist_ok=True)
        for f in os.listdir(self.steps_dir):
            if f.startswith("step_") and f.endswith(".png"):
                os.remove(os.path.join(self.steps_dir, f))

    def _emit(self, kind: str, **kw) -> None:
        """Tell the window about a step. A listener that raises must not stop the run."""
        if self.on_event is None:
            return
        try:
            self.on_event(dict(kind=kind, **kw))
        except Exception:                                # noqa: BLE001
            pass

    def _rollback(self, before: Screen, tries: int = 2) -> bool:
        """BACK until the screen matches the one the step started from."""
        target = before.fingerprint()
        for _ in range(tries):
            try:
                self.device.back()
            except Exception:
                return False
            if self.device.screen().fingerprint() == target:
                return True
        return False

    def _record(self, step: Step, screen: Screen, changed: bool = False) -> None:
        """One row in the history. A recorder that fails is reported, never raised."""
        if self.recorder is None:
            return
        try:
            self.recorder.record(screen, step.action, outcome=step.note, ok=step.ok,
                                 verify=step.witness, verify_ok=step.witness_ok,
                                 screenshot=step.screenshot, changed=changed,
                                 extra={"n": step.n,
                                        "elapsed_s": round(step.elapsed_s, 2),
                                        "source": step.action.source})
        except Exception as exc:
            self.recorder.errors.append(f"agent: {type(exc).__name__}: {exc}")

    def log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    def run(self) -> RunResult:
        t0 = time.time()
        history: list[str] = []
        steps: list[Step] = []
        note = ""
        success = False
        reason = "hit max steps"

        pending: tuple[Step, object, Screen] | None = None
        recent: list[tuple] = []
        rec_pending: tuple[Step, Screen] | None = None

        def mark(step, scr=None):
            """Append the step, and hold it until the next screen says whether it landed.

            The row is written on the next iteration, because that is when the
            witness is checked and the screen can be compared with the one the
            step started from. Writing it at append time would record every step
            as unverified and unchanged.
            """
            nonlocal rec_pending
            steps.append(step)
            rec_pending = (step, scr if scr is not None else screen)
            return step
        for n in range(1, self.max_steps + 1):
            screen = self.device.screen()
            if pending is not None:
                step, witness, before = pending
                ok_w, why_w, _read = verify_mod.check(witness, before, screen)
                step.after_screen = screen          # the post-condition, kept
                step.witness_ok = ok_w
                step.witness_note = why_w
                # a decisive witness that fails means the step did not land, whatever
                # the executor said. A weak one (any new label) is only a note.
                if not ok_w and witness.kind in ("text", "appeared", "gone"):
                    step.ok = False
                    # Closed loop: put the screen back where it was before the
                    # step, then let the model choose again. A failed step that is
                    # left half-applied is how the next decision starts from a
                    # screen nobody planned for.
                    rolled = self._rollback(before)
                    step.note = (step.note or "") + (" | rolled back" if rolled
                                                     else " | rollback did not restore the screen")
                    note = (f"Your last step did not land: {why_w}. "
                            f"{'The screen was put back.' if rolled else 'The screen could not be put back.'} "
                            f"Try a different way.")
                pending = None
            if rec_pending is not None:
                done_step, done_screen = rec_pending
                rec_pending = None
                self._record(done_step, done_screen,
                             changed=(screen.fingerprint() != done_screen.fingerprint()))
            shot = os.path.join(self.out_dir, "steps", f"step_{n:02d}_before.png")
            self.device.screenshot(shot)

            hint = scene_mod.hint(screen)
            hint = (scene_mod.stage(screen) + ". " + hint).strip()
            finished = False
            if self.goal is not None:
                ok, why = self.goal.check(screen)
                if ok:
                    finished = True
                    hint += f" The task looks finished: {why}."
            action = None
            for attempt in range(2):
                t_plan = time.time()
                action = self.planner.plan(self.task, screen, history, note, hint, self.message, self.contact, finished)
                action.elapsed = time.time() - t_plan  # type: ignore[attr-defined]
                err = validate(action, screen)
                if not err:
                    break
                self.log(f"  ! rejected ({err}); re-planning")
                note = f"Your last answer was rejected: {err} Choose a valid action now."
                action.source = "repair"

            assert action is not None
            prompt_text = getattr(self.planner, "last_prompt", "") or ""

            def _step(_prompt=prompt_text, **kw):
                st = Step(**kw)
                st.prompt = _prompt
                return st

            err = validate(action, screen)
            if err:
                # never run an action the executor already refused
                step = _step(n=n, screen=screen, action=action, screenshot=shot, ok=False,
                            note=f"refused: {err}", elapsed_s=getattr(action, "elapsed", 0.0))
                mark(step)
                self.log(f"[{n}] refused: {err}")
                note = f"Your last answer was refused: {err}"
                if len([s for s in steps if not s.ok]) >= 3:
                    reason = "three actions in a row could not run"
                    break
                continue

            if self.guard is not None:
                verdict = self.guard.check(action, screen)
                if not verdict.ok:
                    step = _step(n=n, screen=screen, action=action, screenshot=shot, ok=False,
                                note=f"stopped: {verdict.reason}", elapsed_s=getattr(action, "elapsed", 0.0))
                    mark(step)
                    reason = f"safety stop: {verdict.reason}"
                    self.log(f"[{n}] SAFETY STOP: {verdict.reason}")
                    break
            if action.name == "done":
                if self.goal is None:
                    # Nothing to prove against. Say so; never print "verified".
                    success = True
                    reason = "done, but nothing proved it: no goal was set for this task"
                    mark(_step(n=n, screen=screen, action=action, screenshot=shot,
                                       note="no goal to check",
                                       elapsed_s=getattr(action, "elapsed", 0.0)))
                    self.log(f"[{n}] done, unproven: مفيش هدف أقدر أتحقق منه")
                    break
                proven, why = self.goal.check(screen)
                if proven:
                    success = True
                    reason = f"verified: {why}"
                    step = _step(n=n, screen=screen, action=action, screenshot=shot,
                                note=why, elapsed_s=getattr(action, "elapsed", 0.0))
                    mark(step)
                    self.log(f"[{n}] done, verified: {why}")
                    break
                step = _step(n=n, screen=screen, action=action, screenshot=shot, ok=False,
                            note=f"unproven done: {why}", elapsed_s=getattr(action, "elapsed", 0.0))
                mark(step)
                self.log(f"[{n}] done refused: {why}")
                note = f"You said done, but the screen disagrees: {why}. Keep going."
                continue
            if action.name == "give_up":
                reason = "model gave up"
                mark(_step(n=n, screen=screen, action=action, screenshot=shot))
                break

            witness = verify_mod.witness_for(action, screen)
            self._emit("agent_step", n=n, caption=_caption_of(action))
            res = execute(action, self.device, screen)
            if self.guard is not None:
                self.guard.log({"event": "step", "n": n, "action": action.summary(),
                                "reason": action.reason, "source": action.source,
                                "ok": res.ok, "note": res.note, "xy": res.xy})
            self._emit("agent_step_done", n=n, ok=bool(getattr(res, "ok", False)),
                       caption=_caption_of(action), note=str(getattr(res, "note", "") or ""),
                       evidence=tuple(getattr(res, "evidence", ()) or ()))
            if self.settle:
                time.sleep(self.settle)

            after = os.path.join(self.out_dir, "steps", f"step_{n:02d}_after.png")
            self.device.screenshot(after)

            # how the control was described, not only where it happened to be: the
            # role string is what a skill recorded here can look for in another app
            el = screen.get(action.target) if action.target is not None else None
            selector = ""
            if el is not None:
                role = ("editable" if getattr(el, "editable", False) else
                        "clickable" if getattr(el, "clickable", False) else "plain")
                selector = f"{getattr(el, 'class_name', '')}|{el.label}|{role}"
            step = _step(n=n, screen=screen, action=action, screenshot=shot,
                        resolved_xy=res.xy, target_bounds=res.bounds, ok=res.ok, note=res.note,
                        elapsed_s=getattr(action, "elapsed", 0.0), selector=selector)
            step.witness = witness.describe()
            mark(step)
            pending = (step, witness, screen)
            history.append(f"{n}. {action.summary()} -> {res.note}")
            self.log(f"[{n}] {action.summary():24s} {action.reason[:60]}")
            note = ""

            if not res.ok:
                note = f"Your last action failed: {res.note}."

            # loop breaker: same action, same screen, twice in a row
            if len(steps) >= 2:
                prev = steps[-2]
                if (prev.action.name == action.name and prev.action.target == action.target
                        and screen.fingerprint() == prev.screen.fingerprint()):
                    note = ("You just did that and the screen did not change. "
                            "Choose a different element or a different action.")

            # hard stop: the same tap three times running, with nothing proved.
            # The screen may change under it (a camera opening, a menu sliding in),
            # so the screen check above cannot see this loop; the steps cap would
            # catch it only after burning the rest of the budget.
            recent.append((action.name, action.target))
            if len(recent) >= 3 and len(set(recent[-3:])) == 1 and self.goal is not None:
                proven_now, why_now = self.goal.check(self.device.screen())
                if not proven_now:
                    reason = (f"stuck: the same {action.name} three times and the goal is not "
                              f"reached ({why_now})")
                    self.log(f"[{n}] STOP: {reason}")
                    break

        if rec_pending is not None:
            done_step, done_screen = rec_pending
            self._record(done_step, done_screen, changed=False)
        if self.guard is not None:
            self.guard.log({"event": "run_end", "success": success, "reason": reason,
                            "steps": len(steps), "seconds": round(time.time() - t0, 1)})
        return RunResult(task=self.task, success=success, steps=steps, reason=reason,
                         seconds=time.time() - t0, model_calls=self.planner.calls)

    def save(self, result: RunResult, name: str = "trace.json") -> str:
        path = os.path.join(self.out_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({
                "task": result.task,
                "message": self.message,
                "contact": self.contact,
                "model": os.path.basename(getattr(self.planner.cfg, "model_path", "")),
                "mode": getattr(self.planner.cfg, "mode", "choice"),
                "success": result.success,
                "reason": result.reason,
                "seconds": round(result.seconds, 2),
                "model_calls": result.model_calls,
                "device": getattr(self.device, "kind", "unknown"),
                "steps": result.trace(),
            }, fh, ensure_ascii=False, indent=2)
        return path
