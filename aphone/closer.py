"""Close the program a person named, and nothing else.

Closing is the one action here that can lose work, so this module is deliberately
narrow. It matches windows by the process image that owns them - notepad.exe, not
"a window whose title looks like Notepad" - and it asks the window to close rather
than killing the process, so an unsaved document still gets its own prompt. It
never terminates anything, it never touches a window this program owns, and it
never touches the shell's own windows, because closing the taskbar is not closing
a program.

The enumeration is Windows-only. Everything else is written so the decision can be
tested off Windows with a list of windows in place of the real screen.
"""
from __future__ import annotations

import os
import time

WM_CLOSE = 0x0010

# the shell's own windows: closing one of these is not closing a program
SHELL_CLASSES = ("progman", "workerw", "shell_traywnd", "traynotifywnd",
                 "shell_sec_top_level", "multitaskingviewframe", "windows.ui.core.corewindow")


def windows() -> list[dict]:
    """The top-level windows this machine is showing: hwnd, pid, image, title, class."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    out: list[dict] = []

    def image_of(pid: int) -> str:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value)
            return ""
        finally:
            kernel32.CloseHandle(handle)

    def each(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        out.append({"hwnd": int(hwnd), "pid": int(pid.value), "image": image_of(int(pid.value)),
                    "title": title.value, "class": cls.value})
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
    return out


def targets(program: str, windows_list: list[dict] | None = None) -> list[dict]:
    """The windows that belong to this exact program, and to nothing that merely looks like it."""
    want = os.path.basename(program or "").strip().lower()
    if not want or want.endswith(".lnk"):
        return []
    mine = os.getpid()
    found = []
    for w in (windows_list if windows_list is not None else windows()):
        if (w.get("image") or "").strip().lower() != want:
            continue
        if int(w.get("pid") or 0) == mine:
            continue
        if (w.get("class") or "").strip().lower() in SHELL_CLASSES:
            continue
        if not (w.get("title") or "").strip():
            continue
        found.append(w)
    return found


def _post(hwnd: int) -> bool:
    if os.name != "nt":
        return False
    import ctypes

    return bool(ctypes.windll.user32.PostMessageW(int(hwnd), WM_CLOSE, 0, 0))


def close(program: str, name: str = "", windows_fn=None, poster=None,
          settle_seconds: float = 2.0, sleep=None) -> dict:
    """Ask this program's windows to close, then say what actually happened."""
    lookup = windows_fn or windows
    post = poster or _post
    wait = sleep or time.sleep
    found = targets(program, lookup())
    if not found:
        return {"ok": False, "closed": 0, "still_open": [],
                "why": f"مفيش نافذة مفتوحة لـ {name or program}"}
    asked = []
    for w in found:
        if post(w["hwnd"]):
            asked.append(w)
    if not asked:
        return {"ok": False, "closed": 0, "still_open": [w["title"] for w in found],
                "why": "مقدرتش أبعت طلب القفل للنافذة"}
    if settle_seconds:
        wait(settle_seconds)
    left = targets(program, lookup())
    still = [w["title"] for w in left]
    if still:
        return {"ok": False, "closed": len(asked) - len(still), "still_open": still,
                "why": "النافذة لسه مفتوحة، غالبًا البرنامج بيسأل تحفظ"}
    return {"ok": True, "closed": len(asked), "still_open": [], "why": ""}


def prove(program: str = "notepad.exe", windows_fn=None, poster=None, sleep=None,
          settle_seconds: float = 2.0) -> dict:
    """One honest line about what closing did, for a machine that can be asked."""
    out = close(program, name=program, windows_fn=windows_fn, poster=poster,
                sleep=sleep, settle_seconds=settle_seconds)
    out["program"] = program
    return out
