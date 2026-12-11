"""The lock screen: a PIN before the agent acts, and a hard stop on guessing.

The PIN is never stored. What is stored is a salted PBKDF2 hash, and the check
is constant time. Five wrong tries lock it for a cooling period, and the lock
outlives a restart because the state lives in the same file as the hash.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time

ITERATIONS = 200_000
MIN_LEN = 4
MAX_FAILS = 5
COOLDOWN = 300
SESSION_TTL = 900


class Locked(Exception):
    """Wrong PIN, or too many of them."""


def _hash(pin: str, salt: bytes, iterations: int = ITERATIONS) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations).hex()


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _write(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def set_pin(path: str, pin: str) -> None:
    if not pin.isdigit() or len(pin) < MIN_LEN:
        raise ValueError(f"الرقم السري لازم {MIN_LEN} أرقام على الأقل")
    salt = secrets.token_bytes(16)
    _write(path, {"salt": salt.hex(), "hash": _hash(pin, salt), "iterations": ITERATIONS,
                  "fails": 0, "locked_until": 0.0, "created": time.time()})


def has_pin(path: str) -> bool:
    return bool(_read(path).get("hash"))


def status(path: str, now: float | None = None) -> dict:
    now = now if now is not None else time.time()
    d = _read(path)
    until = float(d.get("locked_until", 0) or 0)
    # Two different states, two different words. "protected" is whether a PIN
    # guards the program; "locked_out" is the cooldown after wrong PINs. Calling
    # both "locked" made the report read the wrong one.
    return {"pin_set": bool(d.get("hash")), "protected": bool(d.get("hash")),
            "fails": int(d.get("fails", 0)),
            "locked_out": until > now, "locked": until > now,
            "seconds_left": max(0, int(until - now))}


def verify(path: str, pin: str, now: float | None = None) -> bool:
    """True only for the right PIN, and only while not locked out."""
    now = now if now is not None else time.time()
    d = _read(path)
    if not d.get("hash"):
        raise Locked("مفيش رقم سري متسطب")
    until = float(d.get("locked_until", 0) or 0)
    if until > now:
        raise Locked(f"مقفول. استنى {int(until - now)} ثانية")
    salt = bytes.fromhex(d["salt"])
    iterations = int(d.get("iterations", ITERATIONS))
    ok = hmac.compare_digest(_hash(pin, salt, iterations), d["hash"])
    if ok:
        d["fails"] = 0
        d["locked_until"] = 0.0
        _write(path, d)
        return True
    d["fails"] = int(d.get("fails", 0)) + 1
    if d["fails"] >= MAX_FAILS:
        d["locked_until"] = now + COOLDOWN
        d["fails"] = 0
        _write(path, d)
        raise Locked(f"غلط {MAX_FAILS} مرات. مقفول {COOLDOWN // 60} دقايق")
    _write(path, d)
    return False


class Session:
    """A short-lived unlock token, so the PIN is typed once per session."""

    def __init__(self, path: str):
        self.path = path
        self.tokens: dict[str, float] = {}

    def unlock(self, pin: str, now: float | None = None) -> str:
        if not verify(self.path, pin, now):
            raise Locked("الرقم السري غلط")
        token = secrets.token_urlsafe(24)
        self.tokens[token] = (now if now is not None else time.time()) + SESSION_TTL
        return token

    def valid(self, token: str, now: float | None = None) -> bool:
        now = now if now is not None else time.time()
        exp = self.tokens.get(token)
        if exp is None:
            return False
        if exp < now:
            self.tokens.pop(token, None)
            return False
        return True

    def lock(self) -> None:
        self.tokens.clear()
