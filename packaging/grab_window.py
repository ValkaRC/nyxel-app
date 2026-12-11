"""Photograph the Nyxel window on the real desktop, or say what was on screen instead.

Offscreen rendering proves the layout and that Qt can shape Arabic; it does not prove that
the same thing happens on a Windows desktop with a real compositor. This finds the window by
its title, brings it forward, and grabs the screen. If the window is not there it still saves
what it saw and exits non-zero, so the picture is never passed off as something it is not.
"""
from __future__ import annotations

import sys
import time


def main(out: str) -> int:
    from PIL import ImageGrab
    from pywinauto import Desktop

    win = None
    try:
        for w in Desktop(backend="uia").windows():
            try:
                title = w.window_text() or ""
            except Exception:
                continue
            if title.strip().lower() in ("nyxel", "نيكسل"):
                win = w
                break
    except Exception as exc:
        print(f"could not list windows: {type(exc).__name__}: {exc}")
    if win is not None:
        try:
            win.set_focus()
        except Exception as exc:
            print(f"could not bring the window forward: {type(exc).__name__}: {exc}")
        time.sleep(1.5)
        print(f"window: {win.window_text()!r}")
    else:
        print("window: not found; photographing the desktop as it is")
    img = ImageGrab.grab()
    img.save(out)
    print(f"saved {out} {img.size[0]}x{img.size[1]}")
    return 0 if win is not None else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "ui-desktop.png"))
