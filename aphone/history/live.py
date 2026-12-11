"""Recording an executor: every action a search takes becomes a row.

The agent loop records its own steps; the map search does not, because it talks to
the device through an executor and never through `Agent`. This wraps any executor
and writes each action with the screen it left behind.

It costs no extra screen read. The executor already returns the screen after the
action, so that is what is stored; "did it change" comes from comparing that screen
with the last one this executor saw, which is bookkeeping in memory. On a phone a
screen read is two seconds, and a history that doubles the cost of the thing it
records is a history that gets turned off.
"""
from __future__ import annotations

from ..graph import fingerprint


class RecordingExecutor:
    def __init__(self, inner, device, recorder, kind: str = "search", predict=None,
                 version: str = "", drill=None):
        self.inner = inner
        self.device = device
        self.recorder = recorder
        self.kind = kind
        self.predict = predict          # screen, action -> the state the map expects
        self.version = version          # which build earned this row
        self.drill = drill              # the frozen-stream drill this walk is running
        self._last = ""
        self._last_screen = None

    def replay(self, path, fp: str = ""):
        out = self.inner.replay(path, fp)
        self._last_screen = out[0] if out and out[0] is not None else None
        self._last = fingerprint(self._last_screen) if self._last_screen is not None else ""
        return out

    def __call__(self, action):
        result = self.inner(action)
        try:
            screen = result[0] if result else None
            ok = bool(result[2]) if result and len(result) > 2 else None
            fp = fingerprint(screen) if screen is not None else ""
            changed = bool(self._last) and fp != self._last
            extra = {"kind": self.kind}
            if self.version:
                extra["version"] = self.version
            # the certification stream's identity and this drill's draw probability: the
            # memo's condition 2, written per row so a stranger can recompute the weight
            if isinstance(self.drill, dict):
                if self.drill.get("stream"):
                    extra["stream"] = self.drill["stream"]
                if self.drill.get("propensity") is not None:
                    extra["propensity"] = self.drill["propensity"]
                if self.drill.get("task"):
                    extra["drill"] = self.drill["task"]
            # what the map expected, next to what happened: p is this column
            if self.predict is not None and self._last_screen is not None:
                try:
                    expected = self.predict(self._last_screen, action) or ""
                except Exception:
                    expected = ""
                if expected:
                    extra["expect"] = expected
                    extra["actual"] = fp
            self._last = fp
            self._last_screen = screen
            self.recorder.record(screen, action, outcome=("اتعمل" if ok else "ماحصلش"),
                                 ok=ok, changed=changed, extra=extra)
        except Exception as exc:                  # a log never breaks the search
            self.recorder.errors.append(f"executor: {type(exc).__name__}: {exc}")
        return result
