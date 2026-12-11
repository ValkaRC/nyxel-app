"""Is Notepad++ a real fallback, or another blind target?

Same probe that keeps failing on Writer, pointed at a different control: the patterns the
document control answers, what each reader returns, and whether a typed Arabic string can
be read back afterwards. The clipboard is a diagnostic here, never the judge.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.getcwd())

from aphone.backends.windows import (PywinautoDriver, WindowsDevice,  # noqa: E402
                                     pattern_text_detail, pattern_value_detail,
                                     raw_element, read_control_text_detail)

TEXT = "مرحبا من الوكيل العربي"
CANDIDATES = [r"C:\Program Files\Notepad++\notepad++.exe",
              r"C:\Program Files (x86)\Notepad++\notepad++.exe"]
EXE = next((p for p in CANDIDATES if os.path.exists(p)), None)
print(f"notepad++ exe: {EXE!r}")
if EXE is None:
    for r in (r"C:\Program Files\Notepad++", r"C:\Program Files (x86)\Notepad++"):
        try:
            print(f"  {r}: {sorted(os.listdir(r))[:12]}")
        except Exception as exc:
            print(f"  {r}: {type(exc).__name__}")
    sys.exit(0)

PIDS = {"ValuePattern": 10002, "TextPattern": 10014, "TextPattern2": 10024,
        "LegacyIAccessible": 10018, "SelectionPattern": 10001}


def patterns(ctrl):
    el = raw_element(ctrl)
    if el is None:
        print("    patterns: no raw element behind the wrapper")
        return
    for name, pid in PIDS.items():
        try:
            el.GetCurrentPattern(pid)
            print(f"    pattern {name}: present")
        except Exception as exc:
            print(f"    pattern {name}: absent ({type(exc).__name__})")


def dump_reads(ctrl, label):
    print(f"  -- reads {label}")
    print(f"     pattern_text:  {pattern_text_detail(ctrl)}")
    print(f"     pattern_value: {pattern_value_detail(ctrl)}")
    print(f"     detail:        {read_control_text_detail(ctrl)}")
    for attr, call in (("iface_text.GetText(-1)", lambda o: o.iface_text.GetText(-1)),
                       ("texts()", lambda o: o.texts()),
                       ("window_text()", lambda o: o.window_text())):
        try:
            print(f"     {attr}: {str(call(ctrl))[:120]!r}")
        except Exception as exc:
            print(f"     {attr}: raised {type(exc).__name__}: {str(exc)[:80]}")


proc = subprocess.Popen([EXE])
drv = PywinautoDriver()
dev = WindowsDevice(drv, settle=0.4)
title = ""
deadline = time.time() + 60
while time.time() < deadline:
    time.sleep(2)
    try:
        title = drv.window_title()
    except Exception:
        title = ""
    if title:
        break
print(f"notepad++ title after launch: {title!r}")
if not title:
    print("REFUSING: Notepad++ did not come to the front")
    proc.terminate()
    sys.exit(2)

tree = drv.foreground_tree()
kinds = {}
found = []


def walk(n):
    kind = getattr(n, "control_type", "") or ""
    kinds[kind] = kinds.get(kind, 0) + 1
    if kind in ("Edit", "Document", "TextDocument"):
        found.append(n)
    for c in (getattr(n, "children", []) or []):
        walk(c)


walk(tree)
print(f"nodes: {sum(kinds.values())}")
print(f"control types: {dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}")
print(f"editable candidates in the tree: {[(getattr(n, 'idx', None), n.control_type, n.name) for n in found]}")

ctrl = None
try:
    ctrl = drv.text_control()
    info = getattr(ctrl, "element_info", None)
    print(f"text_control: {getattr(info, 'control_type', None)!r} name={getattr(info, 'name', '')!r} "
          f"class={getattr(info, 'class_name', '')!r}")
except Exception as exc:
    print(f"text_control raised {type(exc).__name__}: {exc}")

if ctrl is not None:
    patterns(ctrl)
    dump_reads(ctrl, "before typing")

print("type_text ->", dev.type_text(TEXT))
print("last_typing ->", dev.last_typing)
time.sleep(1.0)
if ctrl is not None:
    dump_reads(ctrl, "after typing")
print(f"focused_value: {drv.focused_value()!r}")

# the clipboard: a diagnostic that says whether the keystrokes arrived at all
try:
    from pywinauto.keyboard import send_keys
    send_keys("^a", pause=0.05)
    send_keys("^c", pause=0.05)
    time.sleep(1.0)
    text = ""
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    text = root.clipboard_get() or ""
    root.destroy()
    print(f"clipboard holds {len(text)} chars: contains arabic = {TEXT in text}; head={text[:60]!r}")
except Exception as exc:
    print(f"clipboard diagnostic raised {type(exc).__name__}: {exc}")

try:
    proc.terminate()
except Exception:
    pass
