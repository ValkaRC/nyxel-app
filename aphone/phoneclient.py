"""The phone side of the link, written once so the app has nothing to invent.

This is the client the Android app is built on. It speaks the same one-line JSON
frames the link server answers: pair once with the code the desktop shows, keep
the token, then ask. Every method returns the computer's answer as a dict; a
refusal is an answer, not an exception. Only a network failure raises, because
that is the one thing the phone has to tell the user about differently ("مش
لاقي الكمبيوتر") than a refusal ("الكمبيوتر رفض").

The phone can ask, and it can answer a question the desktop already asked. It
cannot make the desktop do anything the desktop did not raise itself, and it
never sees a shell.
"""
from __future__ import annotations

import json
import socket

DEFAULT_PORT = 47_321
MAX_FRAME = 64_000


class PhoneError(Exception):
    """The computer could not be reached at all."""


class PhoneRefused(Exception):
    """The computer answered, and the answer was no."""


class PhoneClient:
    def __init__(self, host: str, port: int = DEFAULT_PORT, device_id: str = "phone",
                 name: str = "", token: str = "", timeout: float = 5.0):
        self.host = host
        self.port = int(port)
        self.device_id = device_id
        self.name = name or device_id
        self.token = token
        self.timeout = timeout
        self.last_error = ""

    # ------------------------------------------------------------------ wire
    def _send(self, payload: dict) -> dict:
        frame = dict(payload)
        frame.setdefault("device_id", self.device_id)
        if self.token:
            frame.setdefault("token", self.token)
        blob = (json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as conn:
                conn.sendall(blob)
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > MAX_FRAME:
                        break
        except OSError as exc:
            self.last_error = f"مش لاقي الكمبيوتر على الشبكة ({type(exc).__name__})"
            raise PhoneError(self.last_error) from exc
        try:
            answer = json.loads(buf.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            self.last_error = "رد الكمبيوتر مش مفهوم"
            raise PhoneError(self.last_error) from exc
        if not isinstance(answer, dict):
            self.last_error = "رد الكمبيوتر مش مفهوم"
            raise PhoneError(self.last_error)
        self.last_error = str(answer.get("reason", "")) if not answer.get("ok") else ""
        return answer

    def call(self, action: str, **fields) -> dict:
        return self._send(dict(fields, action=action))

    # ---------------------------------------------------------------- pairing
    def pair(self, code: str) -> dict:
        """Pair with the six-digit code the desktop is showing, once."""
        answer = self.call("pair", code=code, name=self.name)
        if answer.get("ok") and answer.get("token"):
            self.token = answer["token"]
        return answer

    @property
    def paired(self) -> bool:
        return bool(self.token)

    # --------------------------------------------------------------- asking
    def ping(self) -> dict:
        return self.call("ping")

    def plan(self, task: str) -> dict:
        """What the computer intends to do, in the same words the desktop shows."""
        return self.call("plan", task=task)

    def request_task(self, task: str) -> dict:
        """Ask the computer to run something. It decides when, and it confirms."""
        return self.call("request_task", task=task, device=self.device_id)

    def requests(self) -> list[dict]:
        return self.call("requests").get("waiting") or []

    def report(self, day: str = "") -> str:
        answer = self.call("report", day=day)
        return answer.get("text", "") if answer.get("ok") else str(answer.get("reason", ""))

    # ------------------------------------------------------------- answering
    def pending(self) -> list[dict]:
        """Steps the desktop is waiting for a human on, with its own wording."""
        return self.call("pending").get("open") or []

    def approve(self, ask_id: str) -> dict:
        return self.call("approve", ask_id=ask_id, device=self.device_id)

    def refuse(self, ask_id: str) -> dict:
        return self.call("refuse", ask_id=ask_id, device=self.device_id)

    # ------------------------------------------------------------------ files
    def find_files(self, query: str, where: str = "", limit: int = 20) -> list[dict]:
        answer = self.call("files_find", query=query, where=where, limit=limit)
        return answer.get("hits") or []

    def file_text(self, path: str) -> str:
        answer = self.call("file_text", path=path)
        return answer.get("text", "") if answer.get("ok") else str(answer.get("reason", ""))

    def stop(self) -> dict:
        return self.call("stop")
