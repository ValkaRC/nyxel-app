"""Device backends. One interface, two implementations.

SimDevice  - the simulated phone. No hardware, renders PNGs, answers taps.
AdbDevice  - a real Android phone over USB, driven with adb only.
"""
from __future__ import annotations

from typing import Protocol

import os
import shlex
import subprocess
import tempfile
import time

from .schema import Screen
from .uia import parse_uiautomator_xml


class DeviceLike(Protocol):
    """What the loop, the search and the verifier are allowed to assume.

    Every backend - simulated, Android over adb, Windows over UIA - must answer
    these five calls and nothing more. A backend that quietly grows its own
    extra step (its own wait, its own retry, its own screen parse) is how two
    behaviours appear for one action.
    """

    kind: str

    def screen(self) -> Screen: ...
    def screenshot(self, path: str) -> str: ...
    def tap(self, x: int, y: int) -> str: ...
    def type_text(self, text: str) -> str: ...
    def back(self) -> str: ...


REQUIRED_DEVICE_METHODS = ("screen", "screenshot", "tap", "type_text", "back")


def missing_device_methods(obj) -> list[str]:
    return [m for m in REQUIRED_DEVICE_METHODS if not callable(getattr(obj, m, None))]


class DeviceError(RuntimeError):
    pass


class SimDevice:
    """Wraps the simulated phone. Same contract as a real device."""

    kind = "sim"

    def __init__(self, out_dir: str = "", seed: int = 0):
        from sim.world import SimPhone

        self.phone = SimPhone()
        self.out_dir = out_dir or tempfile.gettempdir()
        self.frames = 0

    def dump(self) -> str:
        return self.phone.to_xml()

    def screen(self) -> Screen:
        return parse_uiautomator_xml(self.dump())

    def screenshot(self, path: str) -> str:
        from sim.render import render

        img = render(self.phone.tree(), (1080, 2400))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        img.save(path)
        return path

    def tap(self, x: int, y: int) -> str:
        return self.phone.tap(x, y)

    def type_text(self, text: str) -> str:
        return self.phone.type_text(text)

    def scroll(self, direction: str) -> str:
        return self.phone.scroll(direction)

    def back(self) -> str:
        return self.phone._run("back")

    def size(self) -> tuple[int, int]:
        return (1080, 2400)


class AdbDevice:
    """A real phone over USB. Requires: adb on PATH, USB debugging enabled.

    Arabic typing: `adb shell input text` only accepts ASCII, so this class
    broadcasts to ADBKeyboard when it is installed, and says so clearly when
    it is not.
    """

    kind = "adb"

    def __init__(self, serial: str | None = None, adb: str = "adb", ime: str = "adbkeyboard"):
        self.adb = adb
        self.serial = serial
        self.ime = ime
        self._keyboard_ready: bool | None = None

    # ------------------------------------------------------------------ plumbing
    def _cmd(self, *args: str, binary: bool = False) -> bytes:
        base = [self.adb]
        if self.serial:
            base += ["-s", self.serial]
        base += list(args)
        proc = subprocess.run(base, capture_output=True, timeout=60)
        if proc.returncode != 0:
            raise DeviceError(proc.stderr.decode("utf-8", "replace")[-500:])
        return proc.stdout

    def _shell(self, *args: str) -> str:
        return self._cmd("shell", *args).decode("utf-8", "replace")

    def devices(self) -> list[str]:
        out = self._cmd("devices").decode()
        return [ln.split("\t")[0] for ln in out.splitlines()[1:] if "\tdevice" in ln]

    def require_device(self) -> None:
        found = self.devices()
        if not found:
            raise DeviceError("No device. Plug in the phone, enable USB debugging, run: adb devices")
        if not self.serial:
            self.serial = found[0]

    # ------------------------------------------------------------------ reading
    def dump(self) -> str:
        self._shell("uiautomator", "dump", "/sdcard/window_dump.xml")
        xml = self._cmd("exec-out", "cat", "/sdcard/window_dump.xml").decode("utf-8", "replace")
        if "<hierarchy" not in xml:
            raise DeviceError("uiautomator dump returned no hierarchy")
        return xml

    def screen(self) -> Screen:
        return parse_uiautomator_xml(self.dump())

    def screenshot(self, path: str) -> str:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        png = self._cmd("exec-out", "screencap", "-p")
        with open(path, "wb") as fh:
            fh.write(png)
        return path

    def size(self) -> tuple[int, int]:
        out = self._shell("wm", "size")
        for part in out.replace("\n", " ").split():
            if "x" in part and part[0].isdigit():
                w, h = part.split("x")
                return (int(w), int(h))
        return (1080, 2400)

    # ------------------------------------------------------------------ acting
    def tap(self, x: int, y: int) -> str:
        self._shell("input", "tap", str(x), str(y))
        return f"tap({x},{y})"

    def type_text(self, text: str) -> str:
        if self._keyboard_ready is None:
            imes = self._shell("ime", "list", "-s")
            self._keyboard_ready = self.ime in imes
        if self._keyboard_ready:
            payload = text.replace("'", "\\'")
            self._shell("am", "broadcast", "-a", "ADB_INPUT_TEXT", "--es", "msg", f"'{payload}'")
            return "typed via ADBKeyboard"
        ascii_only = text.encode("ascii", "ignore").decode()
        if not ascii_only:
            raise DeviceError(
                "Arabic needs ADBKeyboard: install it, then run "
                "`adb shell ime enable com.android.adbkeyboard/.AdbIME`"
            )
        self._shell("input", "text", shlex.quote(ascii_only))
        return "typed via adb input text (ASCII only)"

    def scroll(self, direction: str) -> str:
        w, h = self.size()
        x = w // 2
        if direction == "up":
            self._shell("input", "swipe", str(x), str(int(h * 0.35)), str(x), str(int(h * 0.75)), "250")
        else:
            self._shell("input", "swipe", str(x), str(int(h * 0.75)), str(x), str(int(h * 0.35)), "250")
        return f"scroll {direction}"

    def back(self) -> str:
        self._shell("input", "keyevent", "4")
        return "back"

    def home(self) -> str:
        self._shell("input", "keyevent", "3")
        return "home"

    def settle(self, seconds: float = 1.0) -> None:
        time.sleep(seconds)
