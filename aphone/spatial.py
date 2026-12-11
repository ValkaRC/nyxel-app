"""Spatial memory: where a named control lived, and whether it still lives there.

A repeat task should not pay the model again for a step it has already decided.
The cache stores the decision keyed by (task, step number, window shape) and the
element as a *relative* description, never a coordinate, so a resized window
still hits. Before acting on a hit it re-finds the element with match.find, which
refuses when the screen is ambiguous or changed too much.

Nothing here can override a fresh decision: a miss, a low score or an ambiguous
screen falls straight through to the model. A hit that turns out wrong is dropped
by the caller with drop(), so the cache heals itself instead of repeating a
mistake.
"""
from __future__ import annotations

import json
import os
import time

from .match import Target, find
from .schema import Action, Element, Screen

MAX_ENTRIES = 500


def window_shape(screen: Screen) -> str:
    """Coarse bucket, so a one-pixel resize is not a new world."""
    return f"{round(screen.width / 100)}x{round(screen.height / 100)}"


def cache_key(task: str, step: int, screen: Screen) -> str:
    return f"{window_shape(screen)}|{step}|{task.strip()[:120]}"


class SpatialCache:
    def __init__(self, path: str = ""):
        self.path = path
        self.entries: dict[str, dict] = {}
        self.hits = 0
        self.misses = 0
        self.stale = 0
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    self.entries = json.load(fh).get("entries", {})
            except (OSError, ValueError):
                self.entries = {}

    # ------------------------------------------------------------------ store
    def remember(self, key: str, element: Element, screen: Screen,
                 action: Action) -> None:
        self.entries[key] = {
            "target": Target.from_element(element, screen).to_dict(),
            "action": action.name,
            "text": action.text,
            "reason": (action.reason or "")[:120],
            "app": screen.package or "",
            "version": getattr(screen, "app_version", "") or "",
            "uses": 0,
            "saved": time.time(),
        }
        if len(self.entries) > MAX_ENTRIES:
            oldest = sorted(self.entries.items(), key=lambda kv: kv[1].get("saved", 0))
            for k, _ in oldest[: len(self.entries) - MAX_ENTRIES]:
                self.entries.pop(k, None)
        self.save()

    def clear(self) -> int:
        """Forget everything remembered about where things were."""
        n = len(self.entries)
        self.entries = {}
        try:
            if self.path and os.path.exists(self.path):
                os.remove(self.path)
        except OSError:
            pass
        return n

    def lookup(self, key: str, screen: Screen) -> tuple[Action | None, float, str]:
        entry = self.entries.get(key)
        if not entry:
            self.misses += 1
            return None, 0.0, "not cached"
        saved_ver = str(entry.get("version") or "")
        now_ver = getattr(screen, "app_version", "") or ""
        if saved_ver and now_ver and saved_ver != now_ver:
            # the app was updated under this memory. Where a control was is not a
            # fact about the new build, so this is a miss, not a guess.
            self.misses += 1
            self.stale += 1
            return None, 0.0, f"the app changed version: {saved_ver} -> {now_ver}"
        target = Target.from_dict(entry["target"])
        el, score, why = find(target, screen)
        if el is None:
            self.misses += 1
            return None, score, why
        if entry["action"] == "type" and not el.editable:
            # the remembered field is no longer a field: do not type into something else
            self.misses += 1
            return None, score, "the remembered field is gone"
        self.hits += 1
        entry["uses"] = int(entry.get("uses", 0)) + 1
        entry["last_used"] = time.time()
        return Action(name=entry["action"], target=el.idx, text=entry.get("text", ""),
                      reason=entry.get("reason", ""), source="cache"), score, "ok"

    def drop(self, key: str) -> None:
        if self.entries.pop(key, None) is not None:
            self.save()

    def save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"entries": self.entries}, fh, ensure_ascii=False)
        os.replace(tmp, self.path)

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {"entries": len(self.entries), "hits": self.hits, "misses": self.misses,
                "stale": self.stale,
                "hit_rate": round(self.hits / total, 3) if total else 0.0}


class CachedPlanner:
    """A planner wrapper: answer from memory when it can justify it, else ask the model."""

    def __init__(self, inner, cache: SpatialCache, step_of=None):
        self.inner = inner
        self.cache = cache
        self.model_calls = 0
        self.cache_hits = 0
        self._step = 0
        self.cfg = getattr(inner, "cfg", None)
        self.calls = 0

    def plan(self, task, screen, history, note="", scene="", message="", contact="",
             finished=False) -> Action:
        self._step = len(history) + 1
        key = cache_key(task, self._step, screen)
        if not finished and not note:
            act, score, why = self.cache.lookup(key, screen)
            if act is not None:
                self.cache_hits += 1
                return act
        action = self.inner.plan(task, screen, history, note, scene, message, contact, finished)
        self.last_prompt = getattr(self.inner, "last_prompt", "")
        self.model_calls += 1
        self.calls += 1
        if action.source == "model" and not finished:
            el = self._anchor(screen, action)
            if el is not None:
                self.cache.remember(key, el, screen, action)
        return action

    @staticmethod
    def _anchor(screen: Screen, action: Action):
        """What a cached action is anchored to: its target, or the field it types into."""
        if action.target is not None:
            return screen.get(action.target)
        if action.name == "type":
            focused = [e for e in screen.elements if e.editable and e.focused]
            return focused[0] if focused else next((e for e in screen.elements if e.editable), None)
        return None

    def forget(self, task: str, step: int, screen: Screen) -> None:
        self.cache.drop(cache_key(task, step, screen))
