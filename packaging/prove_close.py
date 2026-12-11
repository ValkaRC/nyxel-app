"""Prove, on a machine that has a desktop, that closing works and closes the right thing.

Opens Notepad, finds it by its process, asks it to close, and checks that the window
it opened is the one that went away. Prints one JSON line either way.
"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.getcwd())

from aphone import closer  # noqa: E402


def main() -> int:
    before = closer.targets("notepad.exe")
    proc = None
    if not before:
        try:
            proc = subprocess.Popen(["notepad.exe"])
        except OSError as exc:
            print(json.dumps({"ok": False, "why": f"notepad did not start: {exc}"}, ensure_ascii=False))
            return 1
        time.sleep(3)
        before = closer.targets("notepad.exe")
    out = closer.close("notepad.exe", name="المفكرة")
    time.sleep(1)
    after = closer.targets("notepad.exe")
    said = {"ok": bool(before) and bool(out.get("ok")) and not after,
            "opened": len(before), "result": out, "still_open": len(after),
            "titles": [w["title"] for w in before]}
    print(json.dumps(said, ensure_ascii=False))
    if proc is not None and proc.poll() is None:
        proc.terminate()
    return 0 if said["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
