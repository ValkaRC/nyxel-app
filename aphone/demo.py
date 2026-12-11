"""Recording a demonstration with the same vocabulary the agent will act with.

A demonstration is worth nothing if it is recorded through a richer interface than the
one the agent has: the trace would prove what a script could do, not what the agent can.
So every step here is one of the eight calls the harness already keys on - dump, tap,
set_text, swipe, key, shell, launch, provider_dump, close - and nothing else.

Two rules, both about refusing to record a lie:

* **a step is checked before it is kept.** `trace_problems()` runs on every step, and a
  step that fails it is refused at recording time rather than discovered later in an
  analysis. A bad read is the failure that hid on us once already: a control answering
  with its own name looked like an empty field.
* **provenance names the driver as a file and a hash.** The script that drove the
  program, its sha256, when, on which image, which program version, which locale, how
  many steps. A trace without that is an anecdote.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

CALLS = ("dump", "tap", "set_text", "swipe", "key", "shell", "launch",
         "provider_dump", "close")


def digest_tree(node) -> str:
    """A stable hash of the tree a step saw: names, roles and structure, not pixels."""
    h = hashlib.sha256()

    def walk(n, depth=0):
        h.update(f"{depth}|{getattr(n, 'control_type', '')}|{getattr(n, 'name', '')}|"
                 f"{getattr(n, 'value', '')}\n".encode("utf-8"))
        for c in (getattr(n, "children", []) or []):
            walk(c, depth + 1)

    if node is None:
        return ""
    walk(node)
    return "sha256:" + h.hexdigest()[:32]


def controls_of(node) -> list[dict]:
    """Every control as a role and the patterns it answers to, which is what transfers."""
    out: list[dict] = []

    def walk(n):
        role = getattr(n, "control_type", "") or ""
        if role:
            # patterns are named by role as well as by what the node carries: a role is
            # what a different app can match on, and an empty list would say the control
            # can do nothing, which is never true of a control that is on screen
            patterns = []
            if role in ("Edit", "Document", "TextDocument"):
                patterns.append("Text")
                patterns.append("Value")
            if role in ("Button", "MenuItem", "Hyperlink", "SplitButton"):
                patterns.append("Invoke")
            if role in ("List", "Listitem", "Tree", "DataGrid"):
                patterns.append("Selection")
            if getattr(n, "value", "") and "Value" not in patterns:
                patterns.append("Value")
            if getattr(n, "scrollable", False) and "Scroll" not in patterns:
                patterns.append("Scroll")
            out.append({"role": role, "patterns": patterns})
        for c in (getattr(n, "children", []) or []):
            walk(c)

    if node is not None:
        walk(node)
    return out


def count_nodes(node) -> int:
    if node is None:
        return 0
    return 1 + sum(count_nodes(c) for c in (getattr(node, "children", []) or []))


def trace_problems(step: dict) -> list[str]:
    """Everything wrong with one recorded step. Empty list means it may be kept."""
    problems: list[str] = []
    call = step.get("call") or ""
    if call not in CALLS:
        problems.append(f"«{call}» مش من الثمانية")
    if int(step.get("nodes") or 0) <= 0:
        problems.append("الشجرة فاضية: مفيش عقد")
    controls = step.get("controls") or []
    if not controls:
        problems.append("مفيش عناصر في الشجرة")
    for c in controls:
        if not isinstance(c, dict) or not c.get("role"):
            problems.append("عنصر من غير دور")
            break
        if not isinstance(c.get("patterns"), list):
            problems.append("عنصر من غير patterns")
            break
    for key in ("tree_digest", "after_digest"):
        val = str(step.get(key) or "")
        if not val.startswith("sha256:"):
            problems.append(f"{key} ناقص أو مش بصمة")
    if call in ("tap", "set_text"):
        idx = (step.get("args") or {}).get("i")
        if idx is None:
            problems.append(f"{call} من غير عنصر")
        elif int(idx) < 0:
            problems.append(f"{call} على عنصر برقم سالب")
    return problems


class DemoRecorder:
    """Records one demonstration: the calls, the trees, and what may be kept."""

    def __init__(self, driver, path: str, program: str = "", image: str = "",
                 locale: str = "", driver_script: str = ""):
        self.driver = driver
        self.path = path
        self.program = program
        self.image = image
        self.locale = locale
        self.driver_script = driver_script
        self.steps: list[dict] = []
        self.refused: list[dict] = []
        self._last_tree = None

    # ---------------------------------------------------------------- recording
    def _tree(self):
        getter = getattr(self.driver, "foreground_tree", None)
        return getter() if getter else None

    def call(self, name: str, **args):
        """Make one of the eight calls and keep the step, or refuse to keep it."""
        if name not in CALLS:
            raise ValueError(f"«{name}» مش من الثمانية")
        before = self._last_tree if self._last_tree is not None else self._tree()
        result = None
        fn = getattr(self.driver, name, None)
        if fn is None:
            result = None
        else:
            result = fn(**args) if args else fn()
        after = self._tree()
        self._last_tree = after
        step = {
            "step": len(self.steps) + 1,
            "call": name,
            "args": dict(args),
            "nodes": count_nodes(before),
            "controls": controls_of(before),
            "tree_digest": digest_tree(before),
            "after_digest": digest_tree(after),
            "program": self.program,
            "ts": round(time.time(), 3),
        }
        problems = trace_problems(step)
        if problems:
            step["problems"] = problems
            self.refused.append(step)
            raise RuntimeError("الخطوة مرفوضة: " + " · ".join(problems))
        self.steps.append(step)
        return result

    # ------------------------------------------------------------------ output
    def save(self) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            for step in self.steps:
                fh.write(json.dumps(step, ensure_ascii=False) + "\n")
        return self.path

    def provenance(self) -> dict:
        script = self.driver_script
        sha = ""
        if script and os.path.exists(script):
            with open(script, "rb") as fh:
                sha = hashlib.sha256(fh.read()).hexdigest()
        return {
            "driver": os.path.basename(script) if script else "",
            "driver_sha256": sha,
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "image": self.image,
            "program": self.program,
            "locale": self.locale,
            "steps": len(self.steps),
            "refused": len(self.refused),
            "format": "jsonl/1",
        }

    def save_provenance(self, path: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.provenance(), fh, ensure_ascii=False, indent=2)
        return path
