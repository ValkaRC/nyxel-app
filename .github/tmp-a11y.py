"""The same question asked of three controls, plus the column that decides the product:
does the text come back through UIA, through MSAA/IA2, or through the window's own
WM_GETTEXT - and does it contain the Arabic after typing?

UIA is what our driver speaks today. MSAA and IAccessible2 are how most real Windows
applications expose text, so this prints what each channel answers rather than guessing.
"""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import POINTER, byref, c_ubyte, c_ulong, c_ushort, c_void_p

sys.path.insert(0, os.getcwd())

from aphone.backends.windows import (PywinautoDriver, WindowsDevice,  # noqa: E402
                                     pattern_text_detail, pattern_value_detail,
                                     raw_element, read_control_text_detail)

TEXT = "مرحبا من الوكيل العربي"
PIDS = {"ValuePattern": 10002, "TextPattern": 10014, "TextPattern2": 10024,
        "LegacyIAccessible": 10018, "SelectionPattern": 10001}
OBJID_CLIENT = -4
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E


class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", c_ushort), ("Data3", c_ushort),
                ("Data4", c_ubyte * 8)]


IID_IA2 = GUID(0xE89F726E, 0xC4F4, 0x4C19, (c_ubyte * 8)(0xBB, 0x19, 0xB6, 0x47,
                                                         0xD7, 0xFA, 0x84, 0x78))


def qi(punk, iid):
    """QueryInterface through the vtable: (hr, why). hr -1 means the call never happened."""
    try:
        addr = ctypes.cast(punk, c_void_p)
    except Exception:
        try:
            addr = c_void_p(int(punk))
        except Exception as exc:
            return -1, f"no pointer from the interface: {type(exc).__name__}: {exc}"
    try:
        vtbl = ctypes.cast(addr, POINTER(POINTER(c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, POINTER(GUID),
                                POINTER(c_void_p))(vtbl[0])
        out = c_void_p()
        hr = fn(addr, byref(iid), byref(out))
        return int(hr), ""
    except Exception as exc:
        return -1, f"{type(exc).__name__}: {exc}"


def wm_gettext(hwnd):
    try:
        n = ctypes.windll.user32.SendMessageW(hwnd, WM_GETTEXTLENGTH, 0, 0) + 1
        buf = ctypes.create_unicode_buffer(max(n, 8))
        ctypes.windll.user32.SendMessageW(hwnd, WM_GETTEXT, max(n, 8), buf)
        return buf.value
    except Exception:
        return ""


def child_hwnds(root, depth=0, out=None):
    out = out if out is not None else []
    try:
        kids = []
        proc = ctypes.WINFUNCTYPE(ctypes.c_bool, c_void_p, c_void_p)(
            lambda h, p: kids.append(h) or True)
        ctypes.windll.user32.EnumChildWindows(root, proc, 0)
    except Exception:
        return out
    out.extend(kids)
    return out


def msaa(hwnd, label):
    print(f"  -- MSAA {label} hwnd={hwnd}")
    try:
        import comtypes.client
        from ctypes import byref as _byref
        acc = comtypes.client.GetModule("oleacc.dll")
        pacc = POINTER(acc.IAccessible)()
        ctypes.oledll.oleacc.AccessibleObjectFromWindow(
            ctypes.c_void_p(hwnd), OBJID_CLIENT, _byref(acc.IAccessible._iid_),
            _byref(pacc))
    except Exception as exc:
        print(f"     MSAA unavailable: {type(exc).__name__}: {str(exc)[:120]}")
        return
    for name, call in (("accName(0)", lambda: pacc.accName(0)),
                       ("accValue(0)", lambda: pacc.accValue(0)),
                       ("accChildCount", lambda: pacc.accChildCount)):
        try:
            print(f"     {name}: {str(call())[:120]!r}")
        except Exception as exc:
            print(f"     {name}: raised {type(exc).__name__}: {str(exc)[:80]}")
    hr, why = qi(pacc, IID_IA2)
    verdict = "present" if hr == 0 else ("absent" if hr > 0 else "the call never happened")
    print(f"     IAccessible2 QueryInterface hr={hr} ({verdict}) {why}")


def uia_patterns(ctrl):
    el = raw_element(ctrl)
    if el is None:
        print("     no raw element behind the wrapper")
        return
    for name, pid in PIDS.items():
        try:
            el.GetCurrentPattern(pid)
            print(f"     pattern {name}: present")
        except Exception as exc:
            print(f"     pattern {name}: absent ({type(exc).__name__})")


def reads(ctrl, label):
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


def windows_of(root):
    out = []
    for h in child_hwnds(root):
        t = wm_gettext(h)
        if t.strip():
            out.append((h, t[:80]))
    return out


def kill_leftovers():
    """soffice.exe hands off to soffice.bin; terminating the launcher leaves the real
    program and its dialogs on screen, which is how the next probe measured a Save As
    dialog while it thought it was reading a document."""
    for image in ("soffice.bin", "soffice.exe", "notepad++.exe", "AkelPad.exe"):
        subprocess.run(["taskkill", "/IM", image, "/F"], capture_output=True)


def probe(name, exe, wait=60):
    print(f"\n===== {name}")
    kill_leftovers()
    time.sleep(1.0)
    if not os.path.exists(exe):
        print(f"{name}: exe absent at {exe}")
        return
    proc = subprocess.Popen([exe])
    drv = PywinautoDriver()
    dev = WindowsDevice(drv, settle=0.4)
    title = ""
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(2)
        try:
            title = drv.window_title()
        except Exception:
            title = ""
        if title and title not in ("Program Manager", ""):
            break
    print(f"{name}: title {title!r}")
    tree = drv.foreground_tree()
    kinds = {}
    edits = []

    def walk(n):
        k = getattr(n, "control_type", "") or ""
        kinds[k] = kinds.get(k, 0) + 1
        if k in ("Edit", "Document", "TextDocument"):
            edits.append((getattr(n, "idx", None), k, getattr(n, "name", "")))
        for c in (getattr(n, "children", []) or []):
            walk(c)

    walk(tree)
    print(f"{name}: nodes {sum(kinds.values())} types {dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}")
    print(f"{name}: editable candidates {edits}")

    # a dialog that is already open is not the document: close it and say so
    if any("Save As" in t for t in titles()):
        print(f"{name}: a Save As dialog was open before anything was typed; closing it")
        from pywinauto.keyboard import send_keys as _sk
        _sk("{ESC}", pause=0.05)
        time.sleep(1.5)

    ctrl = None
    doc = next((n for n in found if n.control_type == "Document"), None)
    if doc is not None:
        print(f"{name}: using the Document control from the tree, not the first text control")
        try:
            ctrl = drv._foreground().descendants(control_type="Document")[0]
        except Exception as exc:
            print(f"{name}: could not wrap the Document control: {type(exc).__name__}: {exc}")
    try:
        ctrl = ctrl or drv.text_control()
        info = getattr(ctrl, "element_info", None)
        print(f"{name}: text_control {getattr(info, 'control_type', None)!r} "
              f"name={getattr(info, 'name', '')!r}")
        uia_patterns(ctrl)
        reads(ctrl, "before typing")
    except Exception as exc:
        print(f"{name}: text_control raised {type(exc).__name__}: {exc}")

    drv.click(400, 300)
    time.sleep(0.4)
    print(f"{name}: type_text -> {dev.type_text(TEXT)}")
    time.sleep(1.0)
    if ctrl is not None:
        reads(ctrl, "after typing")

    # Writer's DocumentRange.GetText returns E_FAIL, so ask the document's children
    # what they are called: a text provider that refuses its range may still name them
    if ctrl is not None:
        print(f"{name}: children of the text control (name may carry the text)")
        try:
            kids = ctrl.children()
        except Exception:
            kids = []
        for k in kids[:20]:
            try:
                print(f"     {k.element_info.control_type:12s} name={k.element_info.name[:60]!r}")
            except Exception as exc:
                print(f"     child unreadable: {type(exc).__name__}")

    hwnd = ctypes.windll.user32.GetForegroundWindow()
    msaa(hwnd, "foreground window")
    def class_of(h):
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(h, buf, 256)
        return buf.value

    got = [(h, class_of(h), t) for h, t in windows_of(hwnd) if TEXT in t]
    print(f"{name}: WM_GETTEXT children holding the Arabic: {got}")
    for h, cls, _t in got:
        # the frame's IAccessible is not the text control's: ask the window that holds
        # the Arabic whether it speaks IAccessible2
        msaa(h, f"the {cls} window that holds the text")

    try:
        from pywinauto.keyboard import send_keys
        send_keys("^a", pause=0.05)
        send_keys("^c", pause=0.05)
        time.sleep(1.0)
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        text = root.clipboard_get() or ""
        root.destroy()
        print(f"{name}: clipboard {len(text)} chars, contains arabic = {TEXT in text}")
    except Exception as exc:
        print(f"{name}: clipboard diagnostic raised {type(exc).__name__}: {exc}")
    try:
        proc.terminate()
    except Exception:
        pass
    time.sleep(1.0)


def find_exe(name, roots=(r"C:\Program Files", r"C:\Program Files (x86)",
                          r"C:\ProgramData\chocolatey", os.path.expanduser("~"),
                          os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", ""),
                          os.environ.get("ProgramFiles(x86)", ""))):
    roots = tuple(r for r in roots if r)
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if f.lower() == name.lower():
                    return os.path.join(dirpath, f)
            if dirpath.count(os.sep) - root.count(os.sep) > 3:
                _dirs[:] = []
    return ""


akel = find_exe("AkelPad.exe")
print(f"akelpad found at: {akel!r}")
TARGETS = [("writer", r"C:\Program Files\LibreOffice\program\soffice.exe"),
           ("akelpad", akel),
           ("notepad++", r"C:\Program Files\Notepad++\notepad++.exe")]

for label, path in TARGETS:
    try:
        probe(label, path)
    except Exception as exc:
        # one program's failure is a line about that program, not the end of the table
        print(f"{label}: probe raised {type(exc).__name__}: {exc}")
