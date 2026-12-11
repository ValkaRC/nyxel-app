"""The phone as a device, through the resident helper.

`aphone/treeio.py` reads the tree from the helper. This is the rest of the
device: tapping, typing, back and a screenshot, on the same socket, so the agent
drives a real phone through exactly one adapter. The protocol is the one written
down in `android/HELPER.md`.

Actions go by index, not by coordinate. The helper owns an accessibility tree,
where a node is the thing you act on and a coordinate is a guess; so a tap is
resolved against the last tree this adapter read, and the node's own index is what
travels. When nothing is under the point, the coordinate is sent instead and the
helper may dispatch a gesture or refuse, but the adapter never pretends the tap
landed.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import time

from .schema import Screen
from .treeio import ResidentReader


class HelperError(RuntimeError):
    """The helper answered, and the answer was no."""


class HelperDevice:
    """A phone reached over one socket: tree in, actions out."""

    kind = "helper"

    def __init__(self, reader: ResidentReader | None = None, out_dir: str = "",
                 timeout: float = 5.0):
        self.reader = reader or ResidentReader()
        self.out_dir = out_dir or "."
        self.timeout = timeout
        self.last_screen: Screen | None = None
        self.actions = 0

    # ---------------------------------------------------------------- transport
    def _call(self, obj: dict) -> dict:
        payload = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self.reader.connector((self.reader.host, self.reader.port),
                                   timeout=self.timeout) as conn:
            conn.settimeout(self.timeout)
            conn.sendall(payload)
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
        if not buf:
            raise HelperError("the helper closed without an answer")
        try:
            answer = json.loads(buf.decode("utf-8", "replace"))
        except ValueError as exc:
            raise HelperError(f"the helper did not answer with JSON: {exc}") from exc
        if not answer.get("ok", False):
            raise HelperError(answer.get("reason") or "the helper refused")
        return answer

    # ------------------------------------------------------------------- device
    def available(self) -> bool:
        return self.reader.available()

    def screen(self) -> Screen:
        screen = self.reader.read()
        self.last_screen = screen
        return screen

    def dump(self) -> str:
        """No XML here: the helper answers with nodes, not a dump."""
        return ""

    def _element_at(self, x: int, y: int):
        if self.last_screen is None:
            return None
        for el in self.last_screen.elements:
            b = el.bounds
            if b.x1 <= x <= b.x2 and b.y1 <= y <= b.y2:
                return el
        return None

    def tap(self, x: int, y: int) -> dict:
        el = self._element_at(x, y)
        if el is not None:
            answer = self._call({"cmd": "act", "action": "click", "idx": el.idx})
        else:
            answer = self._call({"cmd": "act", "action": "tap", "x": int(x), "y": int(y)})
        self.actions += 1
        return answer

    def type_text(self, text: str) -> dict:
        focused = None
        if self.last_screen is not None:
            focused = next((e for e in self.last_screen.elements if e.editable and e.focused),
                           None)
        req = {"cmd": "act", "action": "type", "text": text}
        if focused is not None:
            req["idx"] = focused.idx
        answer = self._call(req)
        self.actions += 1
        return answer

    def back(self) -> dict:
        answer = self._call({"cmd": "act", "action": "back"})
        self.actions += 1
        return answer

    def screenshot(self, path: str) -> str:
        """A PNG from the helper. Below Android 11 the helper says no, and so do we."""
        answer = self._call({"cmd": "shot"})
        data = answer.get("png_b64") or ""
        if not data:
            # Android below 11 cannot hand a service a screenshot. No picture is
            # not a failed run: the step is recorded with no screenshot and the
            # teaching frames are built from the tree instead.
            return ""
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(base64.b64decode(data))
        return path


def connect(host: str = "127.0.0.1", port: int = 47_322, timeout: float = 5.0,
            out_dir: str = "", retries: int = 3, pause: float = 0.2) -> HelperDevice:
    """A helper that is not up yet is not a failure; give it a moment."""
    reader = ResidentReader(host=host, port=port, timeout=timeout)
    last = ""
    for _ in range(max(1, retries)):
        if reader.available():
            return HelperDevice(reader, out_dir=out_dir, timeout=timeout)
        last = reader.last_error
        time.sleep(pause)
    raise HelperError(f"no helper answering on {host}:{port} ({last})")
