"""Core data types: screen elements, actions, traces.

Everything here is device-agnostic. The same objects are produced whether the
screen came from a real phone (uiautomator XML over adb) or the simulator.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class Bounds:
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def center(self) -> tuple[int, int]:
        return ((self.x1 + self.x2) // 2, (self.y1 + self.y2) // 2)

    @property
    def width(self) -> int:
        return self.x2 - self.x1

    @property
    def height(self) -> int:
        return self.y2 - self.y1

    def contains(self, x: int, y: int) -> bool:
        return self.x1 <= x <= self.x2 and self.y1 <= y <= self.y2

    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)


@dataclass
class Element:
    """One node of the accessibility tree, indexed for the model."""

    idx: int
    class_name: str
    text: str = ""
    desc: str = ""
    resource_id: str = ""
    package: str = ""
    clickable: bool = False
    scrollable: bool = False
    editable: bool = False
    checked: bool = False
    focused: bool = False
    enabled: bool = True
    selected: bool = False
    bounds: Bounds | None = None
    depth: int = 0
    synth: str = ""   # label recovered from descendants (see uia.enrich)

    @property
    def label(self) -> str:
        return (self.text or self.desc or self.synth).strip()

    def to_dict(self) -> dict[str, Any]:
        """One node as a structure, bounds included: a post-condition needs the roles."""
        return {"idx": self.idx, "class_name": self.class_name, "text": self.text,
                "desc": self.desc, "resource_id": self.resource_id,
                "package": self.package, "clickable": self.clickable,
                "scrollable": self.scrollable, "editable": self.editable,
                "checked": self.checked, "focused": self.focused,
                "enabled": self.enabled, "selected": self.selected,
                "depth": self.depth, "synth": self.synth,
                "bounds": ({"x": self.bounds.x1, "y": self.bounds.y1,
                            "x2": self.bounds.x2, "y2": self.bounds.y2}
                           if self.bounds is not None else None)}

    @property
    def short_class(self) -> str:
        cls = self.class_name.rsplit(".", 1)[-1]
        return cls.replace("Layout", "").replace("View", "").replace("Widget", "") or cls

    @property
    def role(self) -> str:
        if self.editable:
            return "input"
        c = self.class_name.lower()
        if "button" in c or "imagebutton" in c:
            return "button"
        if "image" in c:
            return "icon"
        if "edit" in c:
            return "input"
        if self.clickable:
            return "button"
        return "text"

    def to_line(self) -> str:
        """One terse line for the prompt. Every token here costs prefill time."""
        if self.editable:
            head = f"[{self.idx}] input"
        elif self.clickable:
            head = f"[{self.idx}] btn"
        elif self.scrollable:
            head = f"[{self.idx}] list"
        else:
            head = f"[{self.idx}]"
        bits = [head]
        if self.label:
            bits.append(f'"{self.label}"')
        if self.resource_id:
            rid = self.resource_id.rsplit("/", 1)[-1]
            if rid in ("entry", "send", "search_input", "menuitem_search"):
                bits.append(rid)
        if self.focused:
            bits.append("focused")
        if not self.enabled:
            bits.append("disabled")
        if self.checked:
            bits.append("checked")
        return " ".join(bits)


@dataclass
class Screen:
    elements: list[Element]
    width: int
    height: int
    package: str = ""
    activity: str = ""
    raw_xml: str = ""
    source: str = ""          # "resident" or "dump": which reader produced this
    read_ms: float = 0.0      # what that read cost, measured at the reader
    app_version: str = ""     # the build of the app on screen, when the reader can say

    def get(self, idx: int) -> Element | None:
        for el in self.elements:
            if el.idx == idx:
                return el
        return None

    def texts(self) -> list[str]:
        return [el.label for el in self.elements if el.label]

    def to_prompt(self, limit: int = 60) -> str:
        """Compact numbered list. Interaction targets first, then plain text."""
        interactive = [e for e in self.elements if e.clickable or e.editable or e.scrollable]
        other = [e for e in self.elements if e not in interactive and e.label]
        chosen = (interactive + other)[:limit]
        chosen.sort(key=lambda e: e.idx)
        return "\n".join(e.to_line() for e in chosen)

    def to_dict(self) -> dict[str, Any]:
        """The screen as a structure, so a trace is a demonstration and not a picture.

        This is what a skill's pre- and post-conditions have to be written against: the
        elements, their roles and their bounds, not nine lines of a prompt.
        """
        return {"width": self.width, "height": self.height, "package": self.package,
                "activity": self.activity, "app_version": self.app_version,
                "source": self.source, "read_ms": round(self.read_ms, 1),
                "elements": [e.to_dict() for e in self.elements]}

    @classmethod
    def from_dict(cls, data: dict) -> "Screen":
        els = [Element(**{k: v for k, v in e.items()
                          if k in Element.__dataclass_fields__})
               for e in (data.get("elements") or [])]
        for e, raw in zip(els, data.get("elements") or []):
            b = raw.get("bounds")
            if isinstance(b, dict):
                e.bounds = Bounds(b.get("x", 0), b.get("y", 0),
                                  b.get("x2", 0), b.get("y2", 0))
        return cls(elements=els, width=int(data.get("width") or 0),
                   height=int(data.get("height") or 0),
                   package=data.get("package") or "", activity=data.get("activity") or "",
                   app_version=data.get("app_version") or "",
                   source=data.get("source") or "")

    def fingerprint(self) -> str:
        return "|".join(sorted(e.label for e in self.elements if e.label))[:400]


# --------------------------------------------------------------------------- #
# Actions
# --------------------------------------------------------------------------- #

ACTION_NAMES = ("tap", "type", "scroll", "back", "home", "wait", "done", "give_up")


@dataclass
class Action:
    name: str
    target: int | None = None          # element index for tap
    text: str = ""                     # for type
    direction: str = ""                # up/down for scroll
    reason: str = ""                   # model's one-line rationale
    raw: str = ""                      # raw model output, for the trace
    source: str = "model"              # model | repair | guard
    label: str = ""                    # the choice label the model picked

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "target": self.target,
            "text": self.text,
            "direction": self.direction,
            "reason": self.reason,
            "source": self.source,
            "label": self.label,
        }

    def summary(self) -> str:
        if self.label:
            return self.label
        if self.name == "tap":
            return f"tap [{self.target}]"
        if self.name == "type":
            return f'type "{self.text}"'
        if self.name == "scroll":
            return f"scroll {self.direction or 'down'}"
        return self.name


@dataclass
class Step:
    """One observe -> decide -> act cycle, kept for the trace and the video."""

    n: int
    screen: Screen
    action: Action
    screenshot: str = ""
    resolved_xy: tuple[int, int] | None = None
    target_bounds: Bounds | None = None
    ok: bool = True
    note: str = ""
    elapsed_s: float = 0.0
    prompt: str = ""
    witness: str = ""          # what was expected to prove this step
    witness_ok: bool | None = None   # proved from the next screen, when we could tell
    witness_note: str = ""
    # the screen after this step, kept as a structure: a skill's post-condition
    after_screen: Screen | None = None
    # how the control was described to be found, not where it happened to be
    selector: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = {
            "step": self.n,
            "action": self.action.to_dict(),
            "ok": self.ok,
            "note": self.note,
            "elapsed_s": round(self.elapsed_s, 2),
            "resolved_xy": self.resolved_xy,
            "target_bounds": asdict(self.target_bounds) if self.target_bounds else None,
            "screenshot": self.screenshot,
            "screen_elements": len(self.screen.elements),
            "screen_text": "\n".join(self.screen.to_prompt().split("\n")[:9]),
            "prompt": self.prompt,
            "witness": self.witness,
            "witness_ok": self.witness_ok,
            "witness_note": self.witness_note,
            "selector": self.selector,
            "screen_tree": self.screen.to_dict() if self.screen is not None else None,
            "after_tree": (self.after_screen.to_dict()
                           if self.after_screen is not None else None),
        }
        return d


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)
