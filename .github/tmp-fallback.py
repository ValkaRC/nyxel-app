"""Is there a second candidate with a plain Win32 edit control?

One fact only: does 7-Zip's file manager exist on this image, and if so what does its
window look like in the accessibility tree. No recording, no driver work, no decisions.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.getcwd())

from aphone.backends.windows import PywinautoDriver  # noqa: E402
from aphone.demo import count_nodes  # noqa: E402

EXE = r"C:\Program Files\7-Zip\7zFM.exe"

print(f"7zFM exists: {os.path.exists(EXE)} at {EXE}")
if not os.path.exists(EXE):
    roots = [r"C:\Program Files\7-Zip", r"C:\Program Files (x86)\7-Zip"]
    for r in roots:
        try:
            print(f"  {r}: {sorted(os.listdir(r))[:12]}")
        except Exception as exc:
            print(f"  {r}: {type(exc).__name__}")
    sys.exit(0)

proc = subprocess.Popen([EXE])
drv = PywinautoDriver()
title = ""
deadline = time.time() + 60
while time.time() < deadline:
    time.sleep(2)
    try:
        title = drv.window_title()
    except Exception:
        title = ""
    if "7-Zip" in title:
        break
print(f"7-Zip title after launch: {title!r}")
if "7-Zip" not in title:
    print("REFUSING: 7-Zip did not come to the front")
    proc.terminate()
    sys.exit(2)

tree = drv.foreground_tree()
print(f"nodes: {count_nodes(tree)}")

kinds = {}
edits = []


def walk(n, depth=0):
    kind = getattr(n, "control_type", "") or ""
    kinds[kind] = kinds.get(kind, 0) + 1
    if kind in ("Edit", "Document", "TextDocument"):
        edits.append((getattr(n, "idx", None), kind, getattr(n, "name", "")))
    for c in (getattr(n, "children", []) or []):
        walk(c, depth + 1)


walk(tree)
print(f"control types: {dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}")
print(f"editable candidates: {edits}")
try:
    ctrl = drv.text_control()
    info = getattr(ctrl, "element_info", None)
    print(f"text_control: {getattr(info, 'control_type', None)!r} name={getattr(info, 'name', '')!r}")
    from aphone.backends.windows import pattern_text_detail, pattern_value_detail
    print(f"  pattern_text:  {pattern_text_detail(ctrl)}")
    print(f"  pattern_value: {pattern_value_detail(ctrl)}")
    print(f"  window_text:   {str(ctrl.window_text())[:80]!r}")
except Exception as exc:
    print(f"text_control raised {type(exc).__name__}: {exc}")

try:
    proc.terminate()
except Exception:
    pass
