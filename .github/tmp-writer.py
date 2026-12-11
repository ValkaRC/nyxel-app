"""Probe LibreOffice Writer: does the raw TextPattern read the document, before and
after typing, and what does Save As look like in the tree?

The last run could not tell "the document is empty" from "the document cannot be read",
because both came back as "". This one asks each pattern for its answer and its reason,
then drives Save As by role and prints every window that appears.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.getcwd())

from aphone.backends.windows import (PywinautoDriver, WindowsDevice,  # noqa: E402
                                     pattern_text_detail, pattern_value_detail,
                                     read_control_text_detail)

TEXT = "مرحبا من الوكيل العربي"
OUT = os.path.join(os.getcwd(), "writer-probe.txt")


def dump_reads(ctrl, label):
    """Every way we have of reading the control, and the reason when one refuses."""
    print(f"-- reads {label}")
    print(f"   pattern_text:  {pattern_text_detail(ctrl)}")
    print(f"   pattern_value: {pattern_value_detail(ctrl)}")
    print(f"   detail:        {read_control_text_detail(ctrl)}")
    for attr, call in (("iface_text.GetText(-1)", lambda o: o.iface_text.GetText(-1)),
                       ("texts()", lambda o: o.texts()),
                       ("window_text()", lambda o: o.window_text())):
        try:
            print(f"   {attr}: {str(call(ctrl))[:120]!r}")
        except Exception as exc:
            print(f"   {attr}: raised {type(exc).__name__}: {str(exc)[:80]}")

def titles(backend="uia"):
    from pywinauto import Desktop
    out = []
    try:
        for w in Desktop(backend=backend).windows():
            try:
                out.append(w.window_text() or "")
            except Exception:
                pass
    except Exception as exc:
        out.append(f"<enumerate failed: {type(exc).__name__}>")
    return [t for t in out if t]


def show_tree(win, label):
    print(f"--- {label}: {win.window_text()!r}")
    counts = {}
    rows = []
    try:
        kids = win.descendants()
    except Exception as exc:
        print(f"    descendants raised {type(exc).__name__}: {exc}")
        return counts
    for c in kids:
        try:
            k = c.element_info.control_type or ""
            n = c.element_info.name or ""
            aid = c.element_info.automation_id or ""
        except Exception:
            continue
        counts[k] = counts.get(k, 0) + 1
        if k in ("Edit", "ComboBox", "Button", "Document", "Text"):
            rows.append(f"    {k:11s} name={n!r} id={aid!r}")
    for r in rows[:40]:
        print(r)
    print(f"    counts: {counts}")
    return counts


def find_window(pred, seconds, seen):
    from pywinauto import Desktop
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(1.5)
        now = titles()
        fresh = [t for t in now if t not in seen]
        if fresh:
            print(f"  new windows: {fresh}")
            seen |= set(now)
        for w in Desktop(backend="uia").windows():
            try:
                t = w.window_text() or ""
            except Exception:
                continue
            if pred(t):
                return w, t
    return None, ""


proc = subprocess.Popen([r"C:\Program Files\LibreOffice\program\soffice.exe", "--writer"])
drv = PywinautoDriver()
dev = WindowsDevice(drv, settle=0.4)
title = ""
deadline = time.time() + 120
while time.time() < deadline:
    time.sleep(3)
    try:
        title = drv.window_title()
    except Exception:
        title = ""
    if "Writer" in title or "LibreOffice" in title:
        break
print(f"writer title: {title!r}")
if "Writer" not in title:
    print("REFUSING: Writer did not come to the front")
    sys.exit(2)

ctrl = drv.text_control()
print(f"text control: {getattr(getattr(ctrl, 'element_info', None), 'control_type', None)!r} "
      f"name={getattr(getattr(ctrl, 'element_info', None), 'name', '')!r}")
dump_reads(ctrl, "before typing")

drv.click(400, 300)
time.sleep(0.5)
print("type_text ->", dev.type_text(TEXT))
time.sleep(1.0)
dump_reads(ctrl, "after typing")
print(f"focused_value: {drv.focused_value()!r}")

# the clipboard stays a diagnostic, never the judge
try:
    from pywinauto.keyboard import send_keys
    send_keys("^a", pause=0.05)
    send_keys("^c", pause=0.05)
    time.sleep(1.0)
    text = ""
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        text = root.clipboard_get() or ""
        root.destroy()
    except Exception as exc:
        print(f"tkinter clipboard raised {type(exc).__name__}: {exc}")
        import ctypes
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.OpenClipboard(0)
        try:
            h = u32.GetClipboardData(13)
            if h:
                ptr = k32.GlobalLock(h)
                text = ctypes.wstring_at(ptr) if ptr else ""
                k32.GlobalUnlock(h)
        finally:
            u32.CloseClipboard()
    print(f"clipboard holds {len(text)} chars: contains arabic = {TEXT in text}; head={text[:80]!r}")
except Exception as exc:
    print(f"clipboard judge raised {type(exc).__name__}: {exc}")

# Save As, by role, with the windows printed as they appear
seen = set(titles())
print(f"windows before save: {sorted(seen)}")
try:
    from pywinauto.keyboard import send_keys
    send_keys("^s", pause=0.05)
    dlg, dtitle = find_window(lambda t: "Save" in t, 30, seen)
    if dlg is None:
        print("no save dialog appeared within 30s")
        print(f"windows after save: {sorted(titles())}")
        print(f"windows after save (win32 backend): {sorted(titles('win32'))}")
    else:
        print(f"save dialog: {dtitle!r}")
        show_tree(dlg, "save dialog")
        edits = dlg.descendants(control_type="Edit")
        target = None
        for e in edits:
            name = ""
            try:
                name = e.element_info.name or ""
            except Exception:
                pass
            print(f"  edit {name!r}")
            if target is None and any(w in name.lower() for w in ("name", "file", "اسم")):
                target = e
        if target is None and edits:
            target = edits[0]
            print("  no edit named for the file name; taking the first Edit by role")
        if target is None:
            print("REFUSING: the save dialog has no Edit by role")
        else:
            target.set_edit_text(OUT)
            print(f"  path field set to {OUT!r}")
            clicked = False
            for b in dlg.descendants(control_type="Button"):
                label = (b.window_text() or "").strip()
                if label in ("Save", "&Save", "Open", "&Open"):
                    b.click_input()
                    clicked = True
                    print(f"  clicked {label!r}")
                    break
            if not clicked:
                print("REFUSING: no Save button by role")
        seen |= set(titles())
        warn, wtitle = find_window(lambda t: ("Format" in t or "format" in t), 25, seen)
        if warn is not None:
            print(f"format dialog: {wtitle!r}")
            show_tree(warn, "format dialog")
            for b in warn.descendants(control_type="Button"):
                label = (b.window_text() or "").strip()
                if "Use" in label and "ODF" not in label:
                    b.click_input()
                    print(f"  clicked {label!r}")
                    break
        else:
            print("no format dialog appeared within 25s")
    time.sleep(3.0)
    if os.path.exists(OUT):
        import hashlib
        raw = open(OUT, "rb").read()
        print(f"endpoint {OUT}: {len(raw)} bytes sha256={hashlib.sha256(raw).hexdigest()[:16]}")
        for enc in ("utf-8", "utf-16", "cp1256"):
            try:
                text = raw.decode(enc)
            except Exception:
                continue
            print(f"endpoint decoded as {enc}: contains arabic = {TEXT in text}; head={text[:60]!r}")
            break
    else:
        print("no file was written at " + OUT)
except Exception as exc:
    print(f"save path raised {type(exc).__name__}: {exc}")

try:
    proc.terminate()
except Exception:
    pass
