"""The recorder: the one place a step becomes a row.

It sits between the agent and the store. The agent hands it the screen it looked
at, the action it chose, and what came back; the recorder turns the screen into
pruned lines, hashes them, and writes one row.

Two decisions live here rather than in the store, because they are about the
world outside the file:

- **a screenshot is copied in, or it is not kept at all.** The run's own
  screenshots are deleted at the start of the next run, so a row pointing at one
  would be a row pointing at nothing. When a picture is worth keeping, it is
  copied into the history's own folder and the row names the copy.
- **the history never blocks the agent.** A recorder that raises would turn a
  logging problem into a failed task. Every write is wrapped: the error is kept
  on the recorder and reported, the agent carries on.

Nothing here talks to a network. There is no code path that could.
"""
from __future__ import annotations

import os
import shutil
import time

from ..prune import prune, render_lines
from .store import Store, tree_hash

SHOTS_DIR = "shots"
SHOTS_MAX_BYTES = 128 * 1024 * 1024      # the pictures have their own, smaller budget


class Recorder:
    def __init__(self, path: str | None = None, root: str | None = None,
                 device: str = "", model: str = "", enabled: bool = True,
                 store: Store | None = None, clock=time.time):
        self.enabled = enabled
        self.clock = clock
        self.errors: list[str] = []
        self.session = ""
        self.rows = 0
        self.store: Store | None = store
        self.shots_dir = ""
        if not enabled and store is None:
            return
        if self.store is None:
            base = root or os.path.join(os.getcwd(), "state", "history")
            path = path or os.path.join(base, "history.db")
            self.store = Store(path)
        # the pictures live next to whichever store this recorder writes to
        self.shots_dir = os.path.join(os.path.dirname(os.path.abspath(self.store.path)), SHOTS_DIR)
        os.makedirs(self.shots_dir, exist_ok=True)
        self.session = self.store.start_session(device=device, model=model,
                                                ts=self.clock())

    # ------------------------------------------------------------------ rows
    def screen_lines(self, screen) -> tuple[str, int]:
        lines = prune(screen)
        return render_lines(lines), len(screen.elements)

    def observe(self, screen, note: str = "", kind: str = "observe") -> int | None:
        """A screen the agent looked at and did not act on."""
        return self._write(screen=screen, action="", outcome=note, kind=kind)

    def record(self, screen, action, outcome: str = "", ok: bool | None = True,
               verify: str = "", verify_ok: bool | None = None, screenshot: str = "",
               changed: bool = False, extra: dict | None = None) -> int | None:
        """One action: what it was, where, what came back, whether it landed."""
        arg = ""
        target = ""
        if action is not None:
            # The element's own words, not the model's label for its choice: a
            # history that says "tap the third option" cannot answer what was tapped.
            idx = getattr(action, "target", None)
            element = screen.get(idx) if isinstance(idx, int) else None
            target = ((element.label if element else "")
                      or getattr(action, "label", "") or "")
            arg = getattr(action, "text", "") or getattr(action, "direction", "") or ""
        return self._write(screen=screen,
                           action=getattr(action, "name", "") if action else "",
                           target=target, arg=arg, outcome=outcome, ok=ok,
                           verify=verify, verify_ok=verify_ok, screenshot=screenshot,
                           changed=changed, extra=extra)

    def _write(self, screen, action: str = "", target: str = "", arg: str = "",
               outcome: str = "", ok: bool | None = None, verify: str = "",
               verify_ok: bool | None = None, screenshot: str = "", changed: bool = False,
               kind: str = "action", extra: dict | None = None) -> int | None:
        if not self.enabled or self.store is None:
            return None
        try:
            ts = self.clock()
            text, nodes = self.screen_lines(screen)
            shot = self.keep_screenshot(screenshot, ts) if (changed or ok is False) else ""
            row = self.store.add_event(
                ts=ts, kind=kind, app=getattr(screen, "package", "") or "",
                window=getattr(screen, "activity", "") or "", action=action,
                target=target, arg=arg, outcome=outcome, ok=ok, verify=verify,
                verify_ok=verify_ok, tree_text=text, nodes=nodes, screenshot=shot,
                changed=changed, session=self.session, extra=extra)
            self.rows += 1
            return row
        except Exception as exc:                      # never fail the task for a log
            self.errors.append(f"{type(exc).__name__}: {exc}")
            return None

    # ----------------------------------------------------------- pictures
    def keep_screenshot(self, src: str, ts: float | None = None) -> str:
        """Copy a screenshot into the history, or say nothing was kept."""
        if not src or not self.shots_dir or not os.path.exists(src):
            return ""
        try:
            ts = self.clock() if ts is None else ts
            name = "%s-%s%s" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(ts)),
                                os.urandom(3).hex(), os.path.splitext(src)[1] or ".png")
            dst = os.path.join(self.shots_dir, name)
            shutil.copyfile(src, dst)
            self._trim_shots()
            return dst
        except Exception as exc:
            self.errors.append(f"screenshot: {type(exc).__name__}: {exc}")
            return ""

    def _trim_shots(self) -> None:
        try:
            files = [(os.path.getmtime(os.path.join(self.shots_dir, f)), f)
                     for f in os.listdir(self.shots_dir)]
        except OSError:
            return
        total = 0
        for mtime, f in files:
            try:
                total += os.path.getsize(os.path.join(self.shots_dir, f))
            except OSError:
                pass
        for mtime, f in sorted(files):
            if total <= SHOTS_MAX_BYTES:
                break
            p = os.path.join(self.shots_dir, f)
            try:
                size = os.path.getsize(p)
                os.remove(p)
                total -= size
            except OSError:
                pass

    # -------------------------------------------------------------- upkeep
    def stats(self):
        return self.store.stats() if self.store else None

    def close(self) -> None:
        if self.store is not None:
            try:
                self.store.end_session(self.session, ts=self.clock())
            except Exception as exc:
                self.errors.append(f"close: {type(exc).__name__}: {exc}")


def default_path(root: str) -> str:
    return os.path.join(root, "state", "history", "history.db")


def open_recorder(root: str, device: str = "", model: str = "",
                  enabled: bool = True) -> Recorder:
    return Recorder(path=default_path(root), device=device, model=model, enabled=enabled)
