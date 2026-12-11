"""Recipes: record a run once, replay it without the model.

A recipe stores what to do, never where it was on screen. Each step points at an
element by identity (automation id, label, class), so the same recipe works again
after a window moves or a row is added. When the element is gone, replay stops
and says which step drifted instead of tapping somewhere else.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

from .executor import execute, validate
from .schema import Action, Element, Screen

VERSION = 1


@dataclass
class Selector:
    role: str = ""
    name: str = ""
    automation_id: str = ""
    class_name: str = ""
    index: int = 0

    @classmethod
    def from_element(cls, el: Element) -> "Selector":
        return cls(role=el.role, name=el.label, automation_id=el.resource_id,
                   class_name=el.class_name, index=el.idx)

    def score(self, el: Element) -> int:
        s = 0
        if self.automation_id and el.resource_id == self.automation_id:
            s += 4
        if self.name and el.label == self.name:
            s += 3
        elif self.name and el.label and self.name in el.label:
            s += 1
        if self.class_name and el.class_name == self.class_name:
            s += 1
        if self.role and el.role == self.role:
            s += 1
        if self.index and el.idx == self.index:
            s += 1
        return s

    def identity(self, el: Element) -> int:
        """The score without the position bonus: what this element *is*, not where it sits."""
        return self.score(el) - (1 if (self.index and el.idx == self.index) else 0)

    def find(self, screen: Screen, allow_index: bool = False) -> tuple[Element | None, str]:
        """The one element this selector means, or nothing plus the reason.

        Two elements that are the same thing - the same button twice in a list - are
        not a tie to break: picking one is a guess, and a guess that lands on the wrong
        row reports success while doing the wrong thing. So the answer is "ambiguous"
        and the caller stops and asks. The recorded position is scored, and it is
        reported when it is what separated the winner, but on its own it never
        authorises a click: position is the thing that moves.
        """
        rows = [(self.identity(el), el) for el in screen.elements]
        best = max((ident for ident, _el in rows), default=0)
        if best < 3:
            return None, "missing"
        same = [el for ident, el in rows if ident == best]
        if len(same) > 1:
            if allow_index and self.index:
                by_index = [el for el in same if el.idx == self.index]
                if len(by_index) == 1:
                    return by_index[0], "index"
            return None, "ambiguous"
        return same[0], ""

    def resolve(self, screen: Screen) -> Element | None:
        """The element, or None. Kept for callers that only need the answer."""
        return self.find(screen)[0]

    def to_dict(self) -> dict:
        return {"role": self.role, "name": self.name, "automation_id": self.automation_id,
                "class_name": self.class_name, "index": self.index}

    @classmethod
    def from_dict(cls, d: dict) -> "Selector":
        return cls(**{k: d.get(k, "") for k in ("role", "name", "automation_id", "class_name", "index")})


@dataclass
class RecipeStep:
    action: str
    selector: Selector | None = None
    text: str = ""
    direction: str = ""
    note: str = ""

    def to_dict(self) -> dict:
        return {"action": self.action,
                "selector": self.selector.to_dict() if self.selector else None,
                "text": self.text, "direction": self.direction, "note": self.note}

    @classmethod
    def from_dict(cls, d: dict) -> "RecipeStep":
        sel = d.get("selector")
        return cls(action=d["action"], selector=Selector.from_dict(sel) if sel else None,
                   text=d.get("text", ""), direction=d.get("direction", ""), note=d.get("note", ""))


@dataclass
class Recipe:
    name: str
    task: str = ""
    device: str = ""
    steps: list[RecipeStep] = field(default_factory=list)
    expect: str = ""
    created: float = field(default_factory=time.time)
    version: int = VERSION

    # ------------------------------------------------------------------ record
    @classmethod
    def from_steps(cls, name: str, task: str, steps, device: str = "", expect: str = "") -> "Recipe":
        """Record from a finished run: identity only, no coordinates."""
        out = []
        for st in steps:
            a = st.action
            if a.name in ("wait", "give_up"):
                continue
            sel = None
            if a.target is not None:
                el = st.screen.get(a.target)
                if el is not None:
                    sel = Selector.from_element(el)
            out.append(RecipeStep(action=a.name, selector=sel, text=a.text,
                                  direction=a.direction, note=a.reason[:120]))
        return cls(name=name, task=task, device=device, steps=out, expect=expect)

    # -------------------------------------------------------------- save/load
    def to_dict(self) -> dict:
        return {"version": self.version, "name": self.name, "task": self.task,
                "device": self.device, "expect": self.expect, "created": self.created,
                "steps": [s.to_dict() for s in self.steps]}

    def save(self, path: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2)
        return path

    @classmethod
    def load(cls, path: str) -> "Recipe":
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("version") != VERSION:
            raise ValueError(f"recipe version {d.get('version')} is not {VERSION}")
        return cls(name=d["name"], task=d.get("task", ""), device=d.get("device", ""),
                   steps=[RecipeStep.from_dict(s) for s in d.get("steps", [])],
                   expect=d.get("expect", ""), created=d.get("created", 0.0))


@dataclass
class ReplayResult:
    ok: bool
    ran: int = 0
    reason: str = ""
    drift_step: int | None = None
    log: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "ran": self.ran, "reason": self.reason,
                "drift_step": self.drift_step, "log": self.log}


def replay(recipe: Recipe, device, dry_run: bool = False, guard=None,
           settle: float = 0.0) -> ReplayResult:
    """Run a recipe. Stops at the first step whose element is not on screen."""
    res = ReplayResult(ok=True)
    for i, rs in enumerate(recipe.steps, 1):
        screen = device.screen()
        target = None
        if rs.selector is not None:
            target, why = rs.selector.find(screen)
            if target is None:
                res.ok, res.drift_step = False, i
                if why == "ambiguous":
                    # two elements are the same thing: stopping is the only honest answer
                    res.reason = (f"step {i}: more than one element matches this step, so replay "
                                  f"stopped rather than guess which one "
                                  f"({rs.selector.name or rs.selector.class_name or 'unnamed'})")
                    res.log.append({"step": i, "event": "ambiguous", "want": rs.selector.to_dict()})
                    return res
                res.reason = (f"step {i}: the element this recipe used is not on screen "
                              f"({rs.selector.name or rs.selector.class_name or 'unnamed'})")
                res.log.append({"step": i, "event": "drift", "want": rs.selector.to_dict()})
                return res
        action = Action(name=rs.action, target=target.idx if target else None,
                        text=rs.text, direction=rs.direction, source="recipe")
        if dry_run:
            # a dry run cannot satisfy state that only a real tap creates (focus),
            # so it checks that every target resolves and stops there
            res.log.append({"step": i, "event": "would_run", "action": action.summary()})
            res.ran += 1
            continue
        err = validate(action, screen)
        if err:
            res.ok, res.drift_step, res.reason = False, i, f"step {i}: {err}"
            res.log.append({"step": i, "event": "invalid", "error": err})
            return res
        if guard is not None:
            verdict = guard.check(action, screen)
            if not verdict.ok:
                res.ok, res.drift_step, res.reason = False, i, f"step {i}: safety stop, {verdict.reason}"
                res.log.append({"step": i, "event": "blocked", "reason": verdict.reason})
                return res
        out = execute(action, device, screen)
        res.log.append({"step": i, "event": "ran", "action": action.summary(),
                        "ok": out.ok, "note": out.note})
        res.ran += 1
        if not out.ok:
            res.ok, res.drift_step, res.reason = False, i, f"step {i}: {out.note}"
            return res
        if settle:
            time.sleep(settle)
    if recipe.expect and not dry_run:
        screen = device.screen()
        if recipe.expect not in " ".join(screen.texts()):
            res.ok = False
            res.reason = f"ran all steps but did not see {recipe.expect!r} on screen"
    return res
