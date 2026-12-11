"""Taught corrections: what the user said, turned into rules with a confidence.

The model guesses wrong sometimes and the user says so: "لأ، دوس حفظ". That
sentence is evidence, not a command to replay. This module keeps the evidence
and the rule built from it apart:

* an **observation** is one thing that happened: this task, on this screen, the
  agent chose that, the user said this. Observations are never thrown away, and
  they are the only thing that can raise or lower a rule.
* a **rule** is a meaning plus the control that answers it ("save" -> the button
  labelled حفظ), with a confidence that comes from how often it held up. Two
  independent observations of the same shape are worth more than one, and one
  contradiction is worth more than one agreement.

A rule is applied only when the current screen matches the conditions it was
learned under: the sentence must carry one clear, un-negated meaning, and the
control the rule points at must be on this screen, alone and clearly ahead of
anything similar. Otherwise the model is asked, and the refusal is counted.

A wrong rule is worse than no rule, so a rule that gets contradicted drops below
the line where it is allowed to act, and the user's newest word wins.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field

from . import intent as intent_mod
from .match import Target, find
from .schema import Action, Screen

MIN_CONFIDENCE = 0.65     # below this a rule may not act; the model is asked
MIN_SCORE = 0.62          # the control must be found this clearly
VERSION = 2


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


@dataclass
class Observation:
    task: str
    intent: str
    step: int
    chosen: str          # what the agent did, in words
    chosen_target: str   # label of what it picked, if any
    right: str           # what the user said was right
    said: str            # the user's own words
    screen_labels: list  # what the screen offered, normalised
    at: str = ""

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class Rule:
    rule_id: str
    intent: str
    want_label: str
    want_action: str
    want_text: str = ""
    support: int = 1     # observations that agreed
    ok: int = 1          # times it was applied and stood
    bad: int = 0         # times it was applied and was wrong
    app: str = ""        # where it was learned (window/app identity, when we have it)
    steps: list = field(default_factory=list)
    said: str = ""       # the user's words that taught it
    taught_at: str = ""
    last_used: str = ""

    @property
    def confidence(self) -> float:
        """Laplace: one agreement gives 2/3, one contradiction drops it to 1/2."""
        return round((self.ok + 1) / (self.ok + self.bad + 2), 3)

    @property
    def allowed(self) -> bool:
        return self.confidence >= MIN_CONFIDENCE

    def to_json(self) -> dict:
        d = asdict(self)
        d["confidence"] = self.confidence
        return d


class CorrectionStore:
    """Observations and rules, on disk, one file."""

    def __init__(self, path: str):
        self.path = path
        self.observations: list[Observation] = []
        self.rules: list[Rule] = []
        self.applied = 0
        self.refused = 0
        self.last_reason = ""
        self._load()

    # ---------------------------------------------------------------- storage
    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or raw.get("version") != VERSION:
            return
        for row in raw.get("observations") or []:
            try:
                self.observations.append(Observation(**row))
            except TypeError:
                continue
        for row in raw.get("rules") or []:
            row = {k: v for k, v in row.items() if k != "confidence"}
            try:
                self.rules.append(Rule(**row))
            except TypeError:
                continue

    def save(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": VERSION,
                       "observations": [o.to_json() for o in self.observations],
                       "rules": [r.to_json() for r in self.rules]},
                      fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # ----------------------------------------------------------------- teach
    @staticmethod
    def _anchor(screen: Screen, action: Action):
        if action.target is not None:
            return screen.get(action.target)
        if action.name == "type":
            focused = [e for e in screen.elements if e.editable and e.focused]
            return focused[0] if focused else next((e for e in screen.elements if e.editable), None)
        return None

    def teach(self, task: str, step: int, screen: Screen, action: Action, said: str,
              chosen: Action | None = None) -> Rule | None:
        """Record what the user said was right. Returns the rule it produced."""
        anchor = self._anchor(screen, action)
        if anchor is None:
            self.last_reason = "مفيش حاجة واضحة على الشاشة أعلّم عليها"
            return None
        meaning = intent_mod.read(task)
        if not meaning.intent:
            self.last_reason = "مش قادر أفهم من الكلام هو عايز يوصل لإيه"
            return None
        app = (screen.package or screen.activity or "").strip()[:60]
        self.observations.append(Observation(
            task=task, intent=meaning.intent, step=step,
            chosen=(chosen.name if chosen else ""),
            chosen_target=self._label_of(screen, chosen) if chosen else "",
            right=anchor.label or anchor.resource_id or anchor.class_name,
            said=said, screen_labels=sorted({intent_mod._fold(e.label) for e in screen.elements if e.label}),
            at=_now()))

        # an older rule for this meaning that points somewhere else was wrong
        for r in self.rules:
            if r.intent == meaning.intent and r.want_label != anchor.label:
                r.bad += 1
        want_label = anchor.label or anchor.resource_id
        existing = next((r for r in self.rules
                         if r.intent == meaning.intent and r.want_label == want_label
                         and r.want_action == action.name), None)
        if existing is not None:
            existing.support += 1
            existing.ok += 1
            existing.said = said
            if step not in existing.steps:
                existing.steps.append(step)
            self.save()
            self.last_reason = "التصحيح ده كنت عارفه، بقى أوضح"
            return existing
        rule = Rule(rule_id=f"r{len(self.rules) + 1}-{meaning.intent}",
                    intent=meaning.intent, want_label=want_label, app=app,
                    want_action=action.name, want_text=action.text or "",
                    steps=[step], said=said, taught_at=_now())
        self.rules.append(rule)
        self.save()
        self.last_reason = "اتعلمت قاعدة جديدة"
        return rule

    @staticmethod
    def _label_of(screen: Screen, action: Action | None) -> str:
        if action is None or action.target is None:
            return ""
        el = screen.get(action.target)
        return el.label if el is not None else ""

    # ---------------------------------------------------------------- lookup
    def lookup(self, task: str, step: int, screen: Screen) -> tuple[Action | None, float, str]:
        meaning = intent_mod.read(task)
        if not meaning.intent:
            self.refused += 1
            self.last_reason = "الكلام مش واضح، مش هخمّن"
            return None, 0.0, self.last_reason
        if meaning.negated:
            self.refused += 1
            self.last_reason = f"الجملة فيها نفي ({meaning.word})، مش هطبّق قاعدة"
            return None, 0.0, self.last_reason
        if meaning.others:
            self.refused += 1
            self.last_reason = "الجملة فيها أكتر من مطلوب، هسيب الموديل يفكر"
            return None, 0.0, self.last_reason

        candidates = [r for r in self.rules if r.intent == meaning.intent]
        if not candidates:
            self.refused += 1
            self.last_reason = "مفيش قاعدة محفوظة للحالة دي"
            return None, 0.0, self.last_reason

        # a rule learned in one program does not act in another
        here = (screen.package or screen.activity or "").strip()[:60]
        if here:
            candidates = [r for r in candidates if not r.app or r.app == here]
            if not candidates:
                self.refused += 1
                self.last_reason = "القاعدة اتعلمت في برنامج تاني، مش هطبّقها هنا"
                return None, 0.0, self.last_reason
        candidates.sort(key=lambda r: -r.confidence)
        best = candidates[0]
        if not best.allowed:
            self.refused += 1
            self.last_reason = (f"القاعدة دي اتناقضت قبل كده (ثقة {best.confidence})، "
                                f"مش هعتمد عليها")
            return None, 0.0, self.last_reason

        labels = [best.want_label] + intent_mod.screen_words(meaning.intent)
        el, score, why = None, 0.0, "مفيش زرار يطابق"
        for label in labels:
            if not label:
                continue
            for target in (Target(label=label), Target(automation_id=label)):
                el, score, why = find(target, screen)
                if el is not None and score >= MIN_SCORE:
                    break
            if el is not None and score >= MIN_SCORE:
                break
            el = None
        if el is None or score < MIN_SCORE:
            self.refused += 1
            self.last_reason = f"الحاجة اللي اتعلمتها مش على الشاشة دي ({why})"
            return None, score, self.last_reason
        if best.want_action == "type" and not el.editable:
            self.refused += 1
            self.last_reason = "المكان اللي كنت بكتب فيه مش موجود"
            return None, score, self.last_reason

        best.ok += 1
        best.last_used = _now()
        self.applied += 1
        self.last_reason = f"من قاعدة اتعلمتها منك: {best.said}"
        self.save()
        return Action(name=best.want_action, target=el.idx,
                      text=best.want_text or None,
                      reason=f"اتعلّمت منك: {best.said}", source="correction"), score, self.last_reason

    # ---------------------------------------------------------------- preview
    def preview(self, task: str, screen: Screen | None = None) -> Rule | None:
        """Which rule would answer this sentence here, without counting a use.

        Used by the plan preview: it must never raise a rule's confidence or
        spend an "applied" count, because nothing has run yet.
        """
        meaning = intent_mod.read(task)
        if not meaning.intent or meaning.negated or meaning.others:
            return None
        here = ""
        if screen is not None:
            here = (screen.package or screen.activity or "").strip()[:60]
        for r in sorted(self.rules, key=lambda r: -r.confidence):
            if r.intent != meaning.intent or not r.allowed:
                continue
            if here and r.app and r.app != here:
                continue
            if screen is None:
                return r
            labels = [r.want_label] + intent_mod.screen_words(meaning.intent)
            for label in labels:
                if not label:
                    continue
                for target in (Target(label=label), Target(automation_id=label)):
                    el, score, _why = find(target, screen)
                    if el is not None and score >= MIN_SCORE:
                        return r
        return None

    def reject(self, intent: str, want_label: str = "") -> None:
        """The user said a rule was wrong again: count it against the rule."""
        for r in self.rules:
            if r.intent == intent and (not want_label or r.want_label == want_label):
                r.bad += 1
        self.save()

    # ------------------------------------------------------------------ list
    @property
    def items(self) -> list[Rule]:
        return self.rules

    def describe(self) -> list[str]:
        rows = []
        for i, r in enumerate(self.rules, 1):
            verb = {"tap": "أضغط", "type": "أكتب", "key": "أدوس"}.get(r.want_action, r.want_action)
            state = "شغالة" if r.allowed else "موقوفة (اتناقضت)"
            rows.append(f"{i}. «{r.said}» → {verb} على «{r.want_label}» "
                        f"(ثقة {r.confidence}, اتحققت {r.support} مرة، {state})")
        return rows

    def forget(self, number: int) -> bool:
        if 1 <= number <= len(self.rules):
            self.rules.pop(number - 1)
            self.save()
            return True
        return False

    def clear(self) -> int:
        n = len(self.rules)
        self.rules = []
        self.observations = []
        self.save()
        return n


class CorrectedPlanner:
    """Wraps a planner: a rule the user taught first, then whatever is inside."""

    def __init__(self, inner, store: CorrectionStore):
        self.inner = inner
        self.store = store
        self.model_calls = getattr(inner, "model_calls", 0)
        self.calls = 0
        self.cfg = getattr(inner, "cfg", None)
        self.corrections_used = 0
        self.last_note = ""

    def plan(self, task: str, screen: Screen, history: list, *args, **kwargs) -> Action:
        self.calls += 1
        act, score, why = self.store.lookup(task, len(history), screen)
        self.last_note = why
        if act is not None:
            self.corrections_used += 1
            return act
        act = self.inner.plan(task, screen, history, *args, **kwargs)
        self.model_calls = getattr(self.inner, "model_calls", self.model_calls)
        self.last_prompt = getattr(self.inner, "last_prompt", "")
        return act

    def learn(self, task: str, screen: Screen, history: list, action: Action, said: str,
              chosen: Action | None = None):
        return self.store.teach(task, len(history), screen, action, said, chosen=chosen)
