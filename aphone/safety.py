"""Safety gate and audit log.

Three jobs:
  - classify an action as ordinary or destructive,
  - refuse to run a destructive one until a human says yes (or say no in dry-run),
  - write every step to an append-only log so the user can see what happened.

Classification is deliberately blunt. A false "dangerous" costs one confirmation;
a false "safe" can send a message or delete a file without asking.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime

from .schema import Action, Screen

# Words that mean the action has an effect the user might regret.
DESTRUCTIVE = {
    "send": ["إرسال", "ارسال", "send", "submit", "إرسل", "ارسل", "publish", "نشر", "share", "مشاركة"],
    "delete": ["حذف", "delete", "remove", "إزالة", "ازالة", "مسح", "erase", "clear", "تفريغ",
               "format", "تهيئة", "تنسيق القرص", "uninstall", "إلغاء التثبيت"],
    "money": ["شراء", "buy", "pay", "دفع", "purchase", "checkout", "إتمام الطلب", "order", "طلب",
              "subscribe", "اشتراك", "تحويل", "transfer", "donate", "تبرع"],
    "permission": ["سماح", "السماح", "allow", "permission", "صلاحية", "منح", "grant", "تثبيت",
                   "install", "موافقة", "accept", "trust", "الثقة"],
    "account": ["تسجيل الخروج", "logout", "sign out", "حذف الحساب", "تغيير كلمة المرور",
                "reset password", "إعادة تعيين"],
}

MODE_CONFIRM = "confirm"     # ask before anything destructive
MODE_DRYRUN = "dry-run"      # never do anything destructive, log what it would have done
MODE_TRUSTED = "trusted"     # run everything, log everything (opt-in)


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    category: str = "safe"
    needs_confirmation: bool = False


def classify(action: Action, screen: Screen) -> tuple[str, str]:
    """Return (category, the words that triggered it)."""
    parts = [action.label, action.text, action.reason]
    if action.name == "tap" and action.target is not None:
        el = screen.get(action.target)
        if el is not None:
            # the visible label can lie: a button called "متابعة" whose id says
            # delete_all is still a delete. Read the id and class too.
            parts.extend([el.label, el.resource_id, el.class_name])
    haystack = " ".join(p for p in parts if p).lower()
    for category, words in DESTRUCTIVE.items():
        for w in words:
            if w.lower() in haystack:
                return category, w
    return "safe", ""


@dataclass
class SafetyPolicy:
    mode: str = MODE_CONFIRM
    confirmer: object | None = None      # callable(Verdict, Action) -> bool
    log_path: str | None = None
    secure_log: object | None = None      # SecureLog; when set, the log is encrypted at rest
    _log_fh: object | None = field(default=None, repr=False)

    def __post_init__(self):
        # One log, one destination. Two would mean one of them silently wins and
        # the report reads the empty one.
        if self.log_path and self.secure_log is not None:
            raise ValueError("give one log destination: log_path or secure_log, not both")
        if self.log_path:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)

    # -------------------------------------------------------------- logging
    def log(self, event: dict) -> None:
        event = {"ts": time.time(), "at": datetime.now().isoformat(timespec="seconds"), **event}
        if self.secure_log is not None:
            self.secure_log.append(event)
            return
        if not self.log_path:
            return
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")

    # ---------------------------------------------------------------- gate
    def check(self, action: Action, screen: Screen) -> Verdict:
        category, word = classify(action, screen)
        if category == "safe":
            return Verdict(True, "", "safe")

        label = action.label or action.summary()
        if self.mode == MODE_DRYRUN:
            self.log({"event": "blocked_dry_run", "action": label, "category": category, "word": word})
            return Verdict(False, f'dry-run: "{label}" would {category} something, so it was not run',
                           category)

        if self.mode == MODE_TRUSTED:
            self.log({"event": "allowed_trusted", "action": label, "category": category})
            return Verdict(True, "", category)

        # confirm mode: a human has to say yes
        self.log({"event": "confirm_requested", "action": label, "category": category, "word": word})
        approved = False
        if callable(self.confirmer):
            try:
                approved = bool(self.confirmer(category, label, word))
            except Exception as exc:  # a broken dialog must never mean "yes"
                approved = False
                self.log({"event": "confirm_error", "error": str(exc)})
        self.log({"event": "confirm_answer", "action": label, "approved": approved})
        if approved:
            return Verdict(True, "", category)
        return Verdict(False, f'"{label}" needs your confirmation and was not approved', category)

    def describe(self) -> str:
        return {
            MODE_CONFIRM: "asks before anything that sends, deletes, pays or changes permissions",
            MODE_DRYRUN: "shows every step but never sends, deletes, pays or changes permissions",
            MODE_TRUSTED: "runs everything without asking (logs still written)",
        }.get(self.mode, self.mode)
