"""The audit log, encrypted at rest.

On Windows the key is the user's own account, through DPAPI: the log can only be
read by the same Windows user on the same machine, and there is no password for
anyone to lose or write down. Off Windows there is no equivalent, so the log
refuses to write rather than quietly storing plain text.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes


class SecureLogUnavailable(RuntimeError):
    """No way to encrypt on this machine."""


class DpapiCipher:
    """Windows DPAPI, scoped to the current user."""

    entropy = b"aphone-log-v1"

    def _blob(self, data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        blob = ctypes.Structure  # placeholder, replaced below
        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char))]
        return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _call(self, fn, data: bytes, out_flag: int) -> bytes:
        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char))]
        src, _keep = self._blob(data)
        ent, _keep2 = self._blob(self.entropy)
        out = DATA_BLOB()
        ok = fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, 0, ctypes.byref(out))
        if not ok:
            raise SecureLogUnavailable(f"DPAPI call failed ({ctypes.get_last_error()})")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)

    def protect(self, data: bytes) -> bytes:
        if os.name != "nt":
            raise SecureLogUnavailable("DPAPI exists only on Windows")
        return self._call(ctypes.windll.crypt32.CryptProtectData, data, 0x1)

    def unprotect(self, data: bytes) -> bytes:
        if os.name != "nt":
            raise SecureLogUnavailable("DPAPI exists only on Windows")
        return self._call(ctypes.windll.crypt32.CryptUnprotectData, data, 0x1)


class SecureLog:
    """Append-only JSONL where every line is ciphertext."""

    def __init__(self, path: str, cipher=None, allow_plaintext: bool = False):
        self.path = path
        self.cipher = cipher if cipher is not None else DpapiCipher()
        self.plaintext = allow_plaintext
        if not allow_plaintext:
            # fail at construction, not at the first write, so nothing lands in clear
            self.cipher.protect(b"probe")

    def append(self, record: dict) -> None:
        record = dict(record)
        record.setdefault("ts", time.time())
        raw = json.dumps(record, ensure_ascii=False).encode("utf-8")
        payload = raw if self.plaintext else self.cipher.protect(raw)
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="ascii") as fh:
            fh.write(base64.b64encode(payload).decode("ascii") + "\n")

    def read_all(self) -> list[dict]:
        out, bad = [], 0
        if not os.path.exists(self.path):
            return out
        with open(self.path, encoding="ascii", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    blob = base64.b64decode(line)
                    raw = blob if self.plaintext else self.cipher.unprotect(blob)
                    out.append(json.loads(raw.decode("utf-8")))
                except Exception:
                    bad += 1  # a torn or tampered line is skipped, never guessed at
        self.skipped = bad
        return out
