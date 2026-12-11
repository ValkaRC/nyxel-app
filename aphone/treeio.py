"""Where the tree comes from, and what it costs to get it.

Two readers, one interface:

- `ResidentReader` - a long-lived helper already running on the phone (the
  AccessibilityService bridge or an `app_process` daemon), one JSON line over a
  socket, tree back. This is the only path that can fit a 100 ms budget: it does
  not start a process and does not take a screenshot.
- `DumpReader` - `uiautomator dump` (or the Windows UIA dump) as a subprocess.
  Measured here at roughly two seconds; it stays as the fallback, never the hot
  path.

`read()` tries the resident helper first, falls back to the dump, and returns
which one answered and how long it took. A slow resident helper is reported, not
hidden: some OEM builds degrade it badly, and the caller has to be able to see
that and choose.
"""
from __future__ import annotations

import json
import socket
import time
from dataclasses import dataclass, field

from .schema import Screen

RESIDENT_TIMEOUT_S = 0.35      # a helper that cannot answer in this is not resident
SLOW_RESIDENT_MS = 250.0       # beyond this, the fast path is not fast
SLOW_STREAK = 2                # this many slow reads in a row and the fast path is not tried
DEMOTE_S = 60.0                # for this long; a demoted helper costs a step, not a run


@dataclass
class ReadResult:
    screen: Screen
    source: str                 # "resident" | "dump"
    ms: float
    degraded: bool = False      # the resident path answered, but slowly
    note: str = ""

    def to_dict(self) -> dict:
        return {"source": self.source, "ms": round(self.ms, 1),
                "degraded": self.degraded, "note": self.note,
                "nodes": len(self.screen.elements)}


class ResidentReader:
    """One socket, one line, the tree. The helper is on the phone, not here."""

    def __init__(self, host: str = "127.0.0.1", port: int = 47_322,
                 timeout: float = RESIDENT_TIMEOUT_S, connector=None, clock=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        # injectable so the protocol can be exercised on a machine where starting
        # a thread is what breaks, not the protocol
        self.connector = connector or socket.create_connection
        self.last_error = ""
        # Some OEM builds degrade the helper badly. Reporting that per read is not
        # enough: a helper that costs 400 ms every step blows the budget on every
        # step. After SLOW_STREAK slow reads it is demoted for DEMOTE_S, the dump
        # answers in the meantime, and then it gets another chance.
        self.slow_streak = 0
        self.demoted_until = 0.0
        self.clock = clock or time.monotonic

    def demoted(self) -> bool:
        return self.clock() < self.demoted_until

    def note_read(self, ms: float) -> None:
        if ms > SLOW_RESIDENT_MS:
            self.slow_streak += 1
            if self.slow_streak >= SLOW_STREAK:
                self.demoted_until = self.clock() + DEMOTE_S
                self.slow_streak = 0
        else:
            self.slow_streak = 0

    def available(self) -> bool:
        if self.demoted():
            self.last_error = f"demoted for being slow ({DEMOTE_S:.0f}s)"
            return False
        try:
            with self.connector((self.host, self.port), timeout=self.timeout) as c:
                c.sendall(b'{"cmd":"ping"}\n')
                c.settimeout(self.timeout)
                line = c.recv(4096)
                return b'"ok"' in line
        except OSError as exc:
            self.last_error = str(exc)
            return False

    def read(self) -> Screen:
        """Ask the helper for the tree. Raises on any failure; `read()` decides."""
        payload = json.dumps({"cmd": "tree"}).encode() + b"\n"
        t0 = time.perf_counter()
        with self.connector((self.host, self.port), timeout=self.timeout) as c:
            c.sendall(payload)
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = c.recv(65536)
                if not chunk:
                    break
                buf += chunk
        took = (time.perf_counter() - t0) * 1000
        if not buf:
            raise OSError("the resident helper closed without an answer")
        obj = json.loads(buf.decode("utf-8", "replace"))
        if not obj.get("ok", False):
            raise OSError(obj.get("reason") or "the resident helper refused")
        screen = screen_from_payload(obj)
        screen.source = "resident"
        screen.read_ms = round(took, 1)
        return screen


class DumpReader:
    """The old way: ask a device to dump its tree. Slow, and it stays as fallback."""

    def __init__(self, device=None):
        self.device = device

    def available(self) -> bool:
        return self.device is not None

    def read(self) -> Screen:
        t0 = time.perf_counter()
        screen = self.device.screen()
        screen.source = "dump"
        screen.read_ms = round((time.perf_counter() - t0) * 1000, 1)
        return screen


def screen_from_payload(obj: dict) -> Screen:
    """A tree as the helper sends it: the same fields the dump would give."""
    from .schema import Bounds, Element

    els = []
    for i, raw in enumerate(obj.get("nodes") or []):
        b = raw.get("bounds") or [0, 0, 0, 0]
        els.append(Element(idx=int(raw.get("idx", i)),
                           class_name=raw.get("class", ""),
                           text=raw.get("text", "") or "",
                           resource_id=raw.get("id", "") or "",
                           clickable=bool(raw.get("clickable", False)),
                           editable=bool(raw.get("editable", False)),
                           checked=bool(raw.get("checked", False)),
                           scrollable=bool(raw.get("scrollable", False)),
                           focused=bool(raw.get("focused", False)),
                           bounds=Bounds(int(b[0]), int(b[1]), int(b[2]), int(b[3]))))
    screen = Screen(els, width=int(obj.get("width", 0) or 0),
                    height=int(obj.get("height", 0) or 0),
                    package=obj.get("package", "") or "",
                    app_version=(obj.get("version") or obj.get("app_version") or ""))
    return screen


def implausible(screen: Screen) -> str:
    """Why this tree cannot be a real screen, or "" when it can.

    A helper that answers `ok` with no nodes, or with nodes that have no area, is
    answering something, not answering the question. Handing that to the planner
    produces a confident tap on nothing, so it counts as a failed read and the
    next source is tried.
    """
    if not screen.elements:
        return "answered with an empty tree"
    if not any(max(0, e.bounds.x2 - e.bounds.x1) * max(0, e.bounds.y2 - e.bounds.y1) > 0
               for e in screen.elements):
        return "answered with a tree where nothing has any area"
    return ""


def read(resident: ResidentReader | None = None, dump: DumpReader | None = None,
         prefer: str = "resident") -> ReadResult:
    """The tree, from the fastest source that answers, with its cost reported."""
    order = [("resident", resident), ("dump", dump)] if prefer == "resident" \
        else [("dump", dump), ("resident", resident)]
    errors = []
    for name, reader in order:
        if reader is None:
            continue
        if not reader.available():
            # why a source was skipped belongs in the result, not only in a log
            errors.append(f"{name}: {getattr(reader, 'last_error', '') or 'not available'}")
            continue
        t0 = time.perf_counter()
        try:
            screen = reader.read()
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        why = implausible(screen)
        if why:
            errors.append(f"{name}: {why}")
            continue
        ms = (time.perf_counter() - t0) * 1000
        degraded = name == "resident" and ms > SLOW_RESIDENT_MS
        if name == "resident" and hasattr(reader, "note_read"):
            reader.note_read(ms)
        return ReadResult(screen=screen, source=name, ms=ms, degraded=degraded,
                          note="; ".join(errors) if errors else "")
    raise RuntimeError("no tree source answered" + (": " + "; ".join(errors) if errors else ""))
