"""A changed screen should cost one step, not the plan.

The plan is a list of steps, each with what it needs on screen and what would
prove it worked. When a step fails or the screen moves under us, the honest
question is: which steps are still valid?

The answer is local. A step becomes invalid when

* it is the step that failed, or
* something it needs is no longer on the screen, or
* it comes after a step that has to be redone and it depends on that step's
  result (the next step in a chain, or a step anchored to a control the failed
  step was supposed to produce).

Everything else stays. Re-deciding a step is a model call, and on this machine a
model call is ten seconds; keeping five of six steps is the difference between a
ten-second correction and a minute.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .match import normalize_label
from .schema import Screen
from .verify import Witness


@dataclass
class PlannedStep:
    text: str
    anchors: list[str] = field(default_factory=list)   # labels it needs to exist
    produces: list[str] = field(default_factory=list)  # labels it should create
    witness: Witness | None = None
    depends_on: int | None = None                      # the step whose result it uses
    done: bool = False

    def to_json(self) -> dict:
        return {"text": self.text, "anchors": list(self.anchors),
                "produces": list(self.produces), "done": self.done,
                "depends_on": self.depends_on}


def on_screen(screen: Screen) -> set[str]:
    return {normalize_label(e.label or e.resource_id) for e in screen.elements
            if e.label or e.resource_id}


def invalidate(steps: list[PlannedStep], failed: int, screen: Screen) -> list[int]:
    """Which steps must be decided again, after step `failed` went wrong."""
    here = on_screen(screen)
    bad: list[int] = []
    if 0 <= failed < len(steps):
        bad.append(failed)
    produced_by_failure = set()
    if 0 <= failed < len(steps):
        produced_by_failure = {normalize_label(x) for x in steps[failed].produces}
    for i, step in enumerate(steps):
        if i in bad or step.done:
            continue
        missing = [a for a in step.anchors if normalize_label(a) not in here]
        if missing:
            bad.append(i)
            continue
        if i > failed and step.depends_on == failed:
            bad.append(i)
            continue
        if i > failed and produced_by_failure and any(
                normalize_label(a) in produced_by_failure for a in step.anchors):
            bad.append(i)
    return sorted(bad)


def summary(steps: list[PlannedStep], failed: int, screen: Screen) -> dict:
    """What a local replan costs against deciding the whole plan again."""
    bad = invalidate(steps, failed, screen)
    return {"steps": len(steps), "invalidated": len(bad), "indices": bad,
            "kept": len(steps) - len(bad),
            "model_calls_local": len(bad), "model_calls_full": len(steps),
            "saved": len(steps) - len(bad)}
