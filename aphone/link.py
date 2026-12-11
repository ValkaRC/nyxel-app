"""Phone to PC over the local network: pairing, then nothing without a token.

The phone is a network message, so it is treated as untrusted input from the
first byte. A device pairs with a six digit code shown on the PC, keeps a token
from that exchange, and every later request must carry it. Anything not paired,
not on the local network, or not a known action is refused and logged.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import secrets
import time
from dataclasses import dataclass, field

CODE_TTL = 300          # seconds a pairing code stays valid
MAX_ATTEMPTS = 5        # wrong codes before the code is dead
# Everything a paired phone may ask for. The server still has to answer each one;
# being on this list means "allowed to ask", never "will be done".
ALLOWED_ACTIONS = {"ping", "status", "run_recipe", "run_task", "report", "cancel",
                   "files_find", "file_text", "plan", "pending", "approve", "refuse", "stop",
                   "request_task", "requests"}


# --------------------------------------------------------------------- network
def is_lan(address: str) -> bool:
    """True only for addresses on the local network or the loopback."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def pick_bind_address(candidates: list[str]) -> str | None:
    """Choose the LAN address to listen on; never a public one."""
    for addr in candidates:
        if is_lan(addr) and not ipaddress.ip_address(addr).is_loopback:
            return addr
    return None


# --------------------------------------------------------------------- pairing
@dataclass
class Pairing:
    code: str
    created: float
    attempts: int = 0
    locked: bool = False
    device_id: str = ""

    @classmethod
    def new(cls, now: float | None = None) -> "Pairing":
        code = f"{secrets.randbelow(1_000_000):06d}"
        return cls(code=code, created=now if now is not None else time.time())

    @property
    def expired(self) -> bool:
        return time.time() - self.created > CODE_TTL

    def verify(self, guess: str, now: float | None = None) -> tuple[bool, str]:
        now = now if now is not None else time.time()
        if self.locked:
            return False, "locked"
        if now - self.created > CODE_TTL:
            self.locked = True
            return False, "expired"
        if not isinstance(guess, str) or not hmac.compare_digest(guess.strip(), self.code):
            self.attempts += 1
            if self.attempts >= MAX_ATTEMPTS:
                self.locked = True
            return False, "wrong code"
        return True, "ok"


@dataclass
class Device:
    device_id: str
    token: str
    name: str = ""
    paired_at: float = field(default_factory=time.time)
    last_seen: float = 0.0


class LinkGuard:
    """Every request from the phone passes through here before anything runs."""

    def __init__(self, devices: dict[str, Device] | None = None, log=None):
        self.devices: dict[str, Device] = devices or {}
        self.log = log or (lambda rec: None)

    # ------------------------------------------------------------------ pairing
    def pair(self, pairing: Pairing, guess: str, device_id: str, name: str = "") -> dict:
        ok, why = pairing.verify(guess)
        if not ok:
            self.log({"event": "pair_refused", "device_id": device_id[:40], "why": why})
            return {"ok": False, "reason": why}
        if not device_id or len(device_id) > 64:
            return {"ok": False, "reason": "bad device id"}
        token = secrets.token_urlsafe(32)
        self.devices[device_id] = Device(device_id=device_id, token=token, name=name[:60])
        pairing.locked = True  # one device per code
        self.log({"event": "paired", "device_id": device_id, "name": name[:60]})
        return {"ok": True, "token": token}

    # ----------------------------------------------------------------- requests
    def authorize(self, request: dict, peer: str = "") -> tuple[bool, str]:
        if peer and not is_lan(peer):
            self.log({"event": "refused", "why": "not on the local network", "peer": peer})
            return False, "not on the local network"
        if not isinstance(request, dict):
            return False, "not a request"
        device_id = request.get("device_id", "")
        token = request.get("token", "")
        action = request.get("action", "")
        dev = self.devices.get(device_id)
        if dev is None:
            self.log({"event": "refused", "why": "unknown device", "device_id": str(device_id)[:40]})
            return False, "unknown device"
        if not isinstance(token, str) or not hmac.compare_digest(token, dev.token):
            self.log({"event": "refused", "why": "bad token", "device_id": device_id})
            return False, "bad token"
        if action not in ALLOWED_ACTIONS:
            self.log({"event": "refused", "why": "unknown action", "action": str(action)[:40]})
            return False, "unknown action"
        dev.last_seen = time.time()
        return True, "ok"

    def unpaired(self, device_id: str) -> None:
        self.devices.pop(device_id, None)
        self.log({"event": "unpaired", "device_id": device_id})


def encode(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


def decode(blob: bytes, limit: int = 64_000) -> dict | None:
    """Parse a request frame. Anything malformed is simply not a request."""
    if not blob or len(blob) > limit:
        return None
    try:
        obj = json.loads(blob.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return obj if isinstance(obj, dict) else None
