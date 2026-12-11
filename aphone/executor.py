"""Validate and execute one action. This is the only place that touches the phone.

The planner is allowed to be wrong; the executor is not allowed to guess.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import scene as scene_mod
from .schema import Action, Bounds, Screen


@dataclass
class ExecResult:
    ok: bool
    note: str
    xy: tuple[int, int] | None = None
    bounds: Bounds | None = None


def validate(action: Action, screen: Screen) -> str:
    """Return an error string for an unusable action, or '' if it is fine.

    A modal dialog makes most of the screen physically untappable, so actions
    aimed behind it are rejected here instead of silently doing nothing.
    """
    dlg = scene_mod.detect_dialog(screen)
    if dlg and action.name in ("tap", "type", "scroll"):
        allowed = {e.idx for e in dlg}
        if action.name != "tap" or action.target not in allowed:
            names = ", ".join(f'[{e.idx}] "{e.label}"' for e in dlg[:4])
            return f"a dialog is open, so only these buttons work right now: {names}"
    if action.name not in ("tap", "type", "scroll", "back", "wait", "done", "give_up"):
        return f'unknown action "{action.name}"'
    if action.name == "tap":
        if action.target is None:
            return "tap needs a target index"
        el = screen.get(action.target)
        if el is None:
            return f"index {action.target} is not on the screen"
        if el.bounds is None:
            return f"element {action.target} has no bounds"
    if action.name == "type":
        if not action.text.strip():
            return "type needs text"
        if not any(e.editable and e.focused for e in screen.elements):
            editable = [e.idx for e in screen.elements if e.editable]
            if editable:
                return (f"nothing is focused, so typing would go nowhere. The correct action now is "
                        f"a tap on input [{editable[0]}].")
            return "there is no text field on this screen, so do not type."
    if action.name == "scroll" and action.direction not in ("up", "down"):
        action.direction = "down"
    return ""


def _try(fn, *args) -> str:
    """Run a device call; return '' on success or the error text."""
    try:
        fn(*args)
        return ""
    except Exception as exc:  # a stale element, a closed window, a dead adb
        return str(exc) or exc.__class__.__name__


def execute(action: Action, device, screen: Screen) -> ExecResult:
    if action.name == "tap":
        el = screen.get(action.target) if action.target is not None else None
        if el is None or el.bounds is None:
            return ExecResult(False, "invalid target")
        x, y = el.bounds.center
        err = _try(device.tap, x, y)
        if err:
            return ExecResult(False, f"device error: {err}")
        return ExecResult(True, f'tapped "{el.label[:40]}" at ({x},{y})', (x, y), el.bounds)

    if action.name == "type":
        err = _try(device.type_text, action.text)
        if err:
            return ExecResult(False, f"device error: {err}")
        return ExecResult(True, f"typed {len(action.text)} chars")

    if action.name == "scroll":
        err = _try(device.scroll, action.direction or "down")
        if err:
            return ExecResult(False, f"device error: {err}")
        return ExecResult(True, f"scrolled {action.direction or 'down'}")

    if action.name == "back":
        err = _try(device.back)
        if err:
            return ExecResult(False, f"device error: {err}")
        return ExecResult(True, "pressed back")

    if action.name == "wait":
        return ExecResult(True, "waited")

    return ExecResult(True, action.name)
