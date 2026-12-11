"""PORTING.md's five questions, answered on Windows by running them.

Written by the agent that owns the Windows layer, after the Linux run established that a
control can advertise an action and refuse it, can advertise a text write and do nothing,
and can be matched by role and name and still be the wrong control. Every question below
is answered with what happened, or with "could not answer here" and why - never with a
guess dressed as an answer.

One program, one run: Notepad for questions one to four. Question five needs a
custom-drawn surface, and this machine may not have one; if it does not, the probe says
so instead of pretending.
"""
import ctypes
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.getcwd())

from aphone.backends.windows import PywinautoDriver  # noqa: E402

SENTENCE = "مرحبا من البروب. الكتابة بالعربي على ويندوز."
UNANSWERED = "could not answer here"


def wait_for(pred, seconds=12.0, step=0.25):
    end = time.time() + seconds
    while time.time() < end:
        if pred():
            return True
        time.sleep(step)
    return False


def nodes(tree, out=None, depth=0):
    """Every node in the tree, flattened, with its depth kept for the ancestor chain."""
    out = [] if out is None else out
    out.append((depth, tree))
    for child in getattr(tree, "children", []) or []:
        nodes(child, out, depth + 1)
    return out


def find_text_control(tree):
    for depth, node in nodes(tree):
        role = (getattr(node, "role", "") or "").lower()
        name = getattr(node, "name", "") or ""
        if role in ("edit", "text editor") or "text editor" in name.lower():
            return depth, node
    return -1, None


def move_window(title_part, dx, dy, dw, dh):
    """Move and resize the window the ordinary Win32 way, so the tree has to survive it."""
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, None)
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(h, _l):
        length = user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(h, buf, length + 1)
        if title_part in buf.value and user32.IsWindowVisible(h):
            found.append(h)
        return True

    user32.EnumWindows(each, None)
    if not found:
        return None
    rect = ctypes.create_string_buffer(16)
    user32.GetWindowRect(found[0], rect)
    left, top, right, bottom = ctypes.cast(rect, ctypes.POINTER(ctypes.c_int * 4)).contents
    before = (left, top, right - left, bottom - top)
    user32.SetWindowPos(found[0], None, left + dx, top + dy, (right - left) + dw,
                        (bottom - top) + dh, 0x0004 | 0x0010)
    time.sleep(0.8)
    user32.GetWindowRect(found[0], rect)
    left2, top2, right2, bottom2 = ctypes.cast(rect, ctypes.POINTER(ctypes.c_int * 4)).contents
    return {"before": before, "after": (left2, top2, right2 - left2, bottom2 - top2)}


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    said = {"questions": {}, "program": "notepad.exe"}
    drv = PywinautoDriver(backend="uia")

    proc = None
    if not drv.window_title():
        proc = subprocess.Popen(["notepad.exe"])
        wait_for(lambda: bool(drv.window_title()))
    said["window_title"] = drv.window_title()

    # 1. does the document control expose its text, and does Arabic survive typing
    tree = drv.foreground_tree()
    depth, node = find_text_control(tree)
    q1 = {"control_found": node is not None,
          "role": getattr(node, "role", "") if node is not None else "",
          "name": getattr(node, "name", "") if node is not None else "",
          "depth": depth,
          "value_before": getattr(node, "value", "") if node is not None else ""}
    if node is not None:
        drv.focus_text_control()
        drv.type_value(SENTENCE)
        time.sleep(0.6)
        q1["value_after"] = drv.focused_value()
        q1["arabic_round_trips"] = "مرحبا" in (q1.get("value_after") or "")
    else:
        q1["arabic_round_trips"] = False
        q1["why"] = "no text control was exposed, so nothing could be typed into it"
    said["questions"]["1_text_exposed_and_arabic_survives"] = q1

    # 2. does the write tell the truth: the same element read two different ways
    q2 = {"answered": False}
    if node is not None:
        tree2 = drv.foreground_tree()
        _d, node2 = find_text_control(tree2)
        fresh = getattr(node2, "value", "") if node2 is not None else ""
        detail = drv.focused_value_detail() if hasattr(drv, "focused_value_detail") else {}
        q2 = {"answered": True, "value_from_a_fresh_walk": fresh,
              "value_from_the_focused_read": drv.focused_value(),
              "reader_detail": detail,
              "the_two_reads_agree": bool(fresh) and fresh == drv.focused_value()}
    said["questions"]["2_set_text_tells_the_truth"] = q2

    # 3. does the save control accept its action
    q3 = {"answered": False}
    target = os.path.join(out_dir, "probe-saved.txt")
    if os.path.exists(target):
        os.remove(target)
    try:
        from pywinauto.keyboard import send_keys
        send_keys("^s", pause=0.01)
        time.sleep(1.2)
        tree3 = drv.foreground_tree()
        save = None
        for _depth, n in nodes(tree3):
            if (getattr(n, "name", "") or "").strip() in ("Save", "حفظ"):
                save = n
                break
        if save is None:
            q3 = {"answered": False, "why": "no Save control appeared in the tree"}
        else:
            drv.type_value(target)
            time.sleep(0.4)
            drv.press("ENTER")
            time.sleep(1.5)
            q3 = {"answered": True, "save_control": getattr(save, "name", ""),
                  "file_on_disk": os.path.isfile(target),
                  "bytes": os.path.getsize(target) if os.path.isfile(target) else 0,
                  "outside_judge": "the file on disk, not the control's answer"}
    except Exception as exc:                             # noqa: BLE001
        q3 = {"answered": False, "why": f"{type(exc).__name__}: {exc}"}
    said["questions"]["3_save_accepts_its_action"] = q3

    # 4. does the element survive the window being moved and resized
    q4 = {"answered": False}
    moved = move_window(drv.window_title()[:20], 60, 40, 120, 80) if drv.window_title() else None
    if moved:
        tree4 = drv.foreground_tree()
        _d2, node4 = find_text_control(tree4)
        value4 = getattr(node4, "value", "") if node4 is not None else ""
        q4 = {"answered": True, "window": moved,
              "identity_still_resolves": node4 is not None,
              "text_still_there": "مرحبا" in (value4 or ""),
              "rect_now": getattr(node4, "rect", None) if node4 is not None else None}
    else:
        q4 = {"answered": False, "why": "the window could not be moved by title"}
    said["questions"]["4_survives_move_and_resize"] = q4

    # 5. a custom-drawn surface
    candidates = [os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), p)
                  for p in ("Microsoft Office\\root\\Office16\\EXCEL.EXE", "Microsoft Office\\Office16\\EXCEL.EXE")]
    excel = next((c for c in candidates if os.path.isfile(c)), "")
    said["questions"]["5_custom_drawn_surface"] = {
        "answered": False,
        "excel_installed": bool(excel),
        "why": (f"Excel is not installed on this machine, so the grid cannot be probed here"
                if not excel else "Excel is installed but this probe does not drive it yet")}

    said["summary"] = {k: ("answered" if v.get("answered", True) and not v.get("why")
                           else UNANSWERED) for k, v in said["questions"].items()}
    print(json.dumps(said, ensure_ascii=True, indent=1))
    with open(os.path.join(out_dir, "win-probe.json"), "w", encoding="utf-8") as fh:
        json.dump(said, fh, ensure_ascii=False, indent=2)
    if proc is not None and proc.poll() is None:
        proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "nyxel", "win-probe")))
