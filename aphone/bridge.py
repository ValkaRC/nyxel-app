"""What the phone is allowed to do to this computer.

The phone is a control surface, not a second copy of the program. It shows the
current step, it can approve or refuse a step that needs approval, and it can ask
for small things: what happened today, where a file is, what the agent intends to
do next. It cannot run arbitrary commands, cannot read outside the folders it was
given, and cannot approve something the desktop never raised.

Every request goes through the pairing guard first (see link.py). What arrives
here is already from a paired device on the local network. This module answers
with facts and refusals, and it never opens a shell.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

from . import paths
from .link import ALLOWED_ACTIONS

# The bridge only answers these; the guard in link.py decides who may ask.
ALLOWED = tuple(sorted(ALLOWED_ACTIONS))
MAX_FILE_BYTES = 64_000
TEXT_SUFFIXES = (".txt", ".md", ".csv", ".json", ".log", ".py", ".bat", ".ps1")


@dataclass
class Request:
    """A task the phone asked for. It is a request, not a command: the computer
    decides whether and how to run it, with its own confirmation in the way."""
    req_id: str
    task: str
    created: float = field(default_factory=time.time)
    state: str = "waiting"     # waiting / taken / refused
    by: str = ""

    def to_json(self) -> dict:
        return {"req_id": self.req_id, "task": self.task, "created": self.created,
                "state": self.state, "by": self.by}


class RequestQueue:
    """Tasks the phone asked for, kept on disk so they survive a restart."""

    def __init__(self, path: str = ""):
        self.items: dict[str, Request] = {}
        self.path = path
        self._n = 0
        if path:
            self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            return
        for row in raw.get("requests") or []:
            try:
                req = Request(**row)
            except TypeError:
                continue
            self.items[req.req_id] = req
            self._n = max(self._n, int(str(req.req_id).replace("req", "") or 0))

    def save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"requests": [r.to_json() for r in self.items.values()]},
                      fh, ensure_ascii=False, indent=1)

    def add(self, task: str, by: str = "") -> Request | None:
        task = (task or "").strip()
        if not task or len(task) > 400:
            return None
        self._n += 1
        req = Request(req_id=f"req{self._n}", task=task, by=by)
        self.items[req.req_id] = req
        self.save()
        return req

    def waiting(self) -> list[Request]:
        return [r for r in self.items.values() if r.state == "waiting"]

    def take(self, req_id: str, state: str = "taken") -> Request | None:
        req = self.items.get(req_id)
        if req is None or req.state != "waiting":
            return None
        req.state = state
        self.save()
        return req


@dataclass
class Pending:
    ask_id: str
    category: str
    label: str
    consequence: str          # the exact words the desktop shows
    created: float = field(default_factory=time.time)
    decision: str = ""        # "", "approved", "refused"
    decided_by: str = ""

    def to_json(self) -> dict:
        return {"ask_id": self.ask_id, "category": self.category, "label": self.label,
                "consequence": self.consequence, "created": self.created,
                "decision": self.decision, "decided_by": self.decided_by}


class PendingQueue:
    """Steps waiting for a human yes, answerable from the desktop or the phone."""

    def __init__(self):
        self.items: dict[str, Pending] = {}
        self._n = 0

    def ask(self, category: str, label: str, consequence: str) -> Pending:
        self._n += 1
        ask = Pending(ask_id=f"ask{self._n}", category=category, label=label,
                      consequence=consequence)
        self.items[ask.ask_id] = ask
        return ask

    def open(self) -> list[Pending]:
        return [p for p in self.items.values() if not p.decision]

    def decide(self, ask_id: str, approved: bool, by: str = "") -> dict:
        p = self.items.get(ask_id)
        if p is None:
            return {"ok": False, "reason": "مفيش طلب بالرقم ده"}
        if p.decision:
            return {"ok": False, "reason": f"الطلب ده اتحسم خلاص ({p.decision})"}
        p.decision = "approved" if approved else "refused"
        p.decided_by = by or "phone"
        return {"ok": True, "ask_id": p.ask_id, "decision": p.decision,
                "label": p.label}


def _inside(path: str, roots: list[str]) -> bool:
    real = os.path.realpath(path)
    for root in roots:
        rr = os.path.realpath(root)
        if real == rr or real.startswith(rr + os.sep):
            return True
    return False


def make_handler(root: str, log_dir: str, roots: list[str] | None = None,
                 queue: PendingQueue | None = None, stopper=None, requests=None):
    """The request handler the link server calls for a paired device."""
    allowed_roots = roots or [os.path.expanduser("~"), root]
    pending = queue or PendingQueue()
    inbox = requests if requests is not None else RequestQueue(os.path.join(root, "link", "requests.json"))

    def handler(req: dict) -> dict:
        action = str(req.get("action", ""))
        if action not in ALLOWED:
            return {"ok": False, "reason": "الطلب ده مش مسموح من الموبايل"}

        if action == "ping":
            return {"ok": True, "host": os.uname().nodename if hasattr(os, "uname") else "windows",
                    "time": time.strftime("%Y-%m-%d %H:%M")}

        if action == "report":
            from .report import build_report, render_arabic
            from .securelog import SecureLog
            path = os.path.join(log_dir, paths.AUDIT_LOG_NAME)
            if not os.path.exists(path):
                return {"ok": True, "text": "مفيش سجل لسه. البرنامج ماشتغلش ولا مرة."}
            try:
                log = SecureLog(path) if os.name == "nt" else SecureLog(path, allow_plaintext=True)
                rep = build_report(log.read_all(), req.get("day") or None)
                return {"ok": True, "text": render_arabic(rep)}
            except Exception as exc:                      # never leak a traceback to the phone
                return {"ok": False, "reason": f"مش قادر أقرا السجل: {type(exc).__name__}"}

        if action == "files_find":
            from .files import search
            query = str(req.get("query", ""))[:120]
            where = str(req.get("where", "") or os.path.expanduser("~"))
            if not _inside(where, allowed_roots):
                return {"ok": False, "reason": "المجلد ده مش من ضمن المسموح"}
            hits = search(where, query, limit=int(req.get("limit", 20) or 20))
            from dataclasses import asdict
            return {"ok": True, "hits": [asdict(h) for h in hits[:20]]}

        if action == "file_text":
            path = str(req.get("path", ""))
            if not _inside(path, allowed_roots):
                return {"ok": False, "reason": "الملف ده مش من ضمن المسموح"}
            if not os.path.isfile(path):
                return {"ok": False, "reason": "الملف مش موجود"}
            if not path.lower().endswith(TEXT_SUFFIXES):
                return {"ok": False, "reason": "النوع ده مش بتاع نص، مش هبعته"}
            if os.path.getsize(path) > MAX_FILE_BYTES:
                return {"ok": False, "reason": "الملف كبير، مش هبعته على الموبايل"}
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return {"ok": True, "text": fh.read(MAX_FILE_BYTES)}

        if action == "plan":
            from . import plan as plan_mod
            task = str(req.get("task", ""))[:400]
            pl = plan_mod.make(task)
            return {"ok": True, "plan": pl.to_json(), "text": plan_mod.render(pl)}

        if action == "request_task":
            req = inbox.add(str(req.get("task", "")), by=str(req.get("device", "phone")))
            if req is None:
                return {"ok": False, "reason": "المهمة فاضية أو طويلة زيادة"}
            return {"ok": True, "req_id": req.req_id, "state": req.state,
                    "note": "الطلب وصل، والكمبيوتر هو اللي هيقرر ينفذه إمتى"}

        if action == "requests":
            return {"ok": True, "waiting": [r.to_json() for r in inbox.waiting()]}

        if action == "pending":
            return {"ok": True, "open": [p.to_json() for p in pending.open()]}

        if action in ("approve", "refuse"):
            out = pending.decide(str(req.get("ask_id", "")), action == "approve",
                                 by=str(req.get("device", "phone")))
            return out

        if action == "stop":
            if stopper is not None:
                stopper()
            return {"ok": True, "stopped": True}

        return {"ok": False, "reason": "الطلب ده مش مسموح من الموبايل"}

    handler.pending = pending
    handler.requests = inbox
    return handler
