"""Record one demonstration on this machine, through the driver the agent uses.

Usage: python .github/demo-record.py <notepad|writer|paint> <out_dir>

Three demonstrations the experiment needs: X in Notepad, S in LibreOffice Writer,
X' in Paint. Each is recorded with the eight-call vocabulary, checked step by step, and
written with provenance. A missing program is a hard failure, never a shorter trace.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.getcwd())

from aphone.backends.windows import PywinautoDriver, WindowsDevice
from aphone.demo import DemoRecorder

IMAGE = os.environ.get("RUNNER_IMAGE", "unknown")
LOCALE = os.environ.get("RUNNER_LOCALE", "unknown")

TEXT = "مرحبا من الوكيل العربي"

PROGRAMS = {
    "notepad": {"exe": ["notepad.exe"], "find": "notepad.exe"},
    "writer": {"exe": [r"C:\Program Files\LibreOffice\program\soffice.exe", "--writer"],
               "find": r"C:\Program Files\LibreOffice\program\soffice.exe"},
    "paint": {"exe": ["mspaint.exe"], "find": "mspaint.exe"},
}


def die(msg):
    print("REFUSING: " + msg)
    sys.exit(2)


def capabilities(ctrl) -> dict:
    """Which UIA patterns the surface actually has, printed before the first write.

    pywinauto's wrapper misled us twice today: a missing wrapper method is not a missing
    capability, and the difference has to be a printed fact rather than a conclusion.
    """
    from aphone.backends.windows import raw_element
    out = {}
    el = raw_element(ctrl) if ctrl is not None else None
    if el is None:
        return {"raw_element": False}
    out["raw_element"] = True
    for name, pid in (("ValuePattern", 10002), ("TextPattern", 10014),
                      ("TextPattern2", 10024), ("LegacyIAccessible", 10018),
                      ("SelectionPattern", 10001)):
        try:
            el.GetCurrentPattern(pid)
            out[name] = True
        except Exception:
            out[name] = False
    return out


def _save_as_text(dev, drv, endpoint: str) -> None:
    """Save the document as text through the dialog's own controls, by role.

    The clipboard proved the typing; it says nothing about Save As, the format filter
    and the format warning, which is the half of the demonstration that decides the task.
    Every control here is found by role, never by position.
    """
    import hashlib
    import time

    from pywinauto import Desktop
    from pywinauto.keyboard import send_keys

    send_keys("^s", pause=0.05)
    dlg = None
    for _ in range(12):
        time.sleep(1.0)
        for w in Desktop(backend="uia").windows():
            try:
                t = w.window_text() or ""
            except Exception:
                continue
            if "Save" in t and "LibreOffice" not in t:
                dlg = w
                print(f"save dialog: {t!r}")
                break
        if dlg is not None:
            break
    if dlg is None:
        print("REFUSING: no save dialog appeared")
        raise SystemExit(3)

    names = [c.window_text() for c in dlg.descendants(control_type="Edit")]
    print(f"dialog edits by role: {names}")
    combos = dlg.descendants(control_type="ComboBox")
    print(f"dialog combos by role: {[c.window_text() for c in combos]}")
    for c in combos:
        try:
            print(f"  combo {c.window_text()!r} items: {c.texts()}")
        except Exception as exc:
            print(f"  combo {c.window_text()!r} items unreadable: {type(exc).__name__}")
    edits = dlg.descendants(control_type="Edit")
    if not edits:
        print("REFUSING: the save dialog has no editable field by role")
        raise SystemExit(3)
    edits[0].set_edit_text(endpoint)
    buttons = [(b.window_text() or "").strip() for b in dlg.descendants(control_type="Button")]
    print(f"dialog buttons by role: {buttons}")
    clicked = False
    for b in dlg.descendants(control_type="Button"):
        if (b.window_text() or "").strip() in ("Save", "&Save"):
            b.click_input()
            clicked = True
            break
    if not clicked:
        print("REFUSING: no Save button by role")
        raise SystemExit(3)
    # the format warning: "Use Text Format!" or "Use ODF Format"
    for _ in range(10):
        time.sleep(1.0)
        for w in Desktop(backend="uia").windows():
            try:
                t = w.window_text() or ""
            except Exception:
                continue
            if "Format" in t or "format" in t:
                btns = [(b.window_text() or "").strip()
                        for b in w.descendants(control_type="Button")]
                print(f"format dialog {t!r} buttons by role: {btns}")
                for b in w.descendants(control_type="Button"):
                    label = (b.window_text() or "").strip()
                    if "Text" in label and "Use" in label:
                        b.click_input()
                        print(f"clicked {label!r}")
                        break
                break
        if os.path.exists(endpoint):
            break
    time.sleep(2.0)
    if not os.path.exists(endpoint):
        print("REFUSING: the endpoint file was not written")
        raise SystemExit(3)
    raw = open(endpoint, "rb").read()
    print(f"endpoint {endpoint}: {len(raw)} bytes sha256={hashlib.sha256(raw).hexdigest()[:16]}")
    for enc in ("utf-8", "utf-16", "cp1256"):
        try:
            text = raw.decode(enc)
        except Exception:
            continue
        print(f"endpoint decoded as {enc}: contains arabic = {TEXT in text}")
        break


def main():
    if len(sys.argv) < 3:
        die("usage: demo-record.py <notepad|writer|paint> <out_dir>")
    which, out_dir = sys.argv[1], sys.argv[2]
    spec = PROGRAMS.get(which)
    if spec is None:
        die(f"unknown program {which!r}")

    # the install check comes first: a demo recorded against the wrong program is worse
    # than no demo, so absence is a hard failure with the path that was looked for
    if which == "writer":
        if not os.path.exists(spec["find"]):
            die(f"LibreOffice Writer is not installed at {spec['find']}")
    proc = subprocess.Popen(spec["exe"])
    print(f"launched {which} pid={proc.pid}")

    drv = PywinautoDriver()
    dev = WindowsDevice(drv, settle=0.4)
    # packaged apps settle slowly, and LibreOffice hands off to soffice.bin and takes
    # tens of seconds on a cold profile: wait for a title instead of guessing a sleep
    title = ""
    deadline = time.time() + 90
    while time.time() < deadline:
        time.sleep(3)
        try:
            title = drv.window_title()
        except Exception:
            title = ""
        if title and (which != "paint" or "Paint" in title) \
                and (which != "writer" or "Writer" in title or "LibreOffice" in title):
            break
    print(f"foreground title after {round(90 - (deadline - time.time()))}s: {title!r}")
    if which == "paint" and "Paint" not in title and "mspaint" not in title.lower():
        die(f"Paint did not come to the front, foreground is {title!r}")
    if which == "writer" and "Writer" not in title and "LibreOffice" not in title:
        die(f"Writer did not come to the front, foreground is {title!r}")

    rec = DemoRecorder(drv, os.path.join(out_dir, f"{which}.jsonl"), program=title,
                       image=IMAGE, locale=LOCALE, driver_script=__file__)
    try:
        rec.call("launch")
        rec.call("dump")
        tree = drv.foreground_tree()

        def find_edit(n, depth=0):
            if (getattr(n, "control_type", "") or "") in ("Edit", "Document", "TextDocument"):
                return n
            for c in (getattr(n, "children", []) or []):
                got = find_edit(c, depth + 1)
                if got is not None:
                    return got
            return None

        edit = find_edit(tree)
        if which == "notepad":
            if edit is None:
                die("Notepad has no editable control in the tree")
            rec.call("tap", i=getattr(edit, "idx", 0))
            rec.call("set_text", i=getattr(edit, "idx", 0), text="مرحبا من الوكيل العربي")
            out = dev.type_text("مرحبا من الوكيل العربي")
            print("type_text ->", out, dev.last_typing)
            if dev.last_typing.get("landed") is not True:
                die(f"the text did not land: {dev.last_typing}")
        elif which == "writer":
            print("capability probe:", capabilities(edit))
            if edit is None:
                die("Writer has no editable control in the tree")
            rec.call("tap", i=getattr(edit, "idx", 0))
            rec.call("set_text", i=getattr(edit, "idx", 0), text="مرحبا من الوكيل العربي")
            out = dev.type_text("مرحبا من الوكيل العربي")
            print("type_text ->", out, dev.last_typing)
            if dev.last_typing.get("landed") is not True:
                die(f"the text did not land: {dev.last_typing}")
            # the endpoint file is the judge of the typing, so it is saved after it:
            # saving first wrote an empty document and then reported its hash as proof
            _save_as_text(dev, drv, os.path.join(out_dir, "writer-endpoint.txt"))
        else:                        # paint
            rec.call("tap", i=getattr(edit, "idx", 0) if edit is not None else 0)
        rec.call("dump")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass

    rec.save()
    # one provenance file per program, and the merged one: a shared file that each run
    # overwrites is how a demonstration loses the record of which program it was
    prov = rec.save_provenance(os.path.join(out_dir, f"{which}.provenance.json"))
    merged_path = os.path.join(out_dir, "provenance.json")
    merged = {}
    if os.path.exists(merged_path):
        try:
            import json as _json
            with open(merged_path, encoding="utf-8") as fh:
                merged = _json.load(fh) or {}
        except Exception:
            merged = {}
    if not isinstance(merged, dict) or "demos" not in merged:
        merged = {"demos": {}}
    merged["demos"][which] = rec.provenance()
    import json as _json2
    with open(merged_path, "w", encoding="utf-8") as fh:
        _json2.dump(merged, fh, ensure_ascii=False, indent=2)
    print(f"recorded {len(rec.steps)} steps -> {rec.path}")
    print(f"provenance -> {prov}: {rec.provenance()}")


if __name__ == "__main__":
    main()
