"""What a chat window exposes to UI Automation, measured before a sender is built.

A sender that cannot read the recipient back cannot promise the right person, so this
probe answers, per window: is there a tree at all, is there a search box, does a list
carry row names, is there a message box whose value reads back, is there a Send button.

Two windows are measured:

  standin  a chat window this file draws with Qt (search box, three rows, message box,
           Send). It is the same window the sender's proof will drive, so a result here
           is a result for the harness as well as for the question.
  real     a messaging app installed on this machine, if one can be installed. On a
           runner with no account it sits on its sign-in screen, which is enough to
           answer "tree or no tree" and not enough to answer "row names".

Nothing is sent anywhere. The stand-in's Send writes a file in the out folder.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

OUT = sys.argv[1] if len(sys.argv) > 1 else "probe-chat"
os.makedirs(OUT, exist_ok=True)

TEXT_TYPES = {"Edit", "Document", "TextDocument"}
LIST_TYPES = {"List", "ListItem", "DataItem", "TreeItem", "Table", "DataGrid"}
BUTTON_TYPES = {"Button", "SplitButton", "Hyperlink"}
SEARCH_HINTS = ("search", "بحث", "ابحث", "find")


def _info(ctrl):
    try:
        return ctrl.element_info
    except Exception:
        return None


def walk(ctrl, depth=0, out=None, limit=600):
    """Flatten the tree, breadth first by depth, capped. A custom-drawn app returns one."""
    out = out if out is not None else []
    if len(out) >= limit or depth > 14:
        return out
    info = _info(ctrl)
    node = {
        "type": (getattr(info, "control_type", "") or ""),
        "name": (getattr(info, "name", "") or "")[:80],
        "id": (getattr(info, "automation_id", "") or "")[:80],
        "depth": depth,
    }
    try:
        r = ctrl.rectangle()
        node["rect"] = [r.left, r.top, r.right, r.bottom]
    except Exception:
        node["rect"] = None
    try:
        node["focusable"] = bool(getattr(info, "is_keyboard_focusable", False))
    except Exception:
        node["focusable"] = False
    if node["type"] in TEXT_TYPES:
        try:
            node["value"] = (ctrl.get_value() or "")[:120]
        except Exception:
            try:
                node["value"] = (ctrl.window_text() or "")[:120]
            except Exception:
                node["value"] = ""
    out.append(node)
    try:
        kids = ctrl.children()
    except Exception:
        kids = []
    for kid in kids:
        walk(kid, depth + 1, out, limit)
    return out


def measure(ctrl, shot: str) -> dict:
    nodes = walk(ctrl)
    types = {}
    for n in nodes:
        types[n["type"] or "?"] = types.get(n["type"] or "?", 0) + 1
    edits = [n for n in nodes if n["type"] in TEXT_TYPES]
    lists = [n for n in nodes if n["type"] in LIST_TYPES]
    named_rows = [n for n in nodes if n["type"] in ("ListItem", "DataItem", "TreeItem") and n["name"]]
    buttons = [n for n in nodes if n["type"] in BUTTON_TYPES and n["name"]]
    search = [n for n in nodes if any(h in (n["name"] + " " + n["id"]).lower() for h in SEARCH_HINTS)]
    sends = [n for n in buttons if any(w in n["name"].lower() for w in ("send", "إرسال", "ارسال", "بعت"))]
    shot_ok = False
    try:
        from PIL import ImageGrab
        ImageGrab.grab().save(shot)
        shot_ok = os.path.isfile(shot)
    except Exception:
        pass
    return {
        "title": _title(ctrl),
        "nodes": len(nodes),
        "control_types": dict(sorted(types.items(), key=lambda kv: -kv[1])[:12]),
        "tree_or_opaque": "tree" if len(types) > 2 else "opaque",
        "edits": edits[:6],
        "edit_count": len(edits),
        "lists": [{"type": n["type"], "name": n["name"], "id": n["id"]} for n in lists[:6]],
        "named_rows": [n["name"] for n in named_rows[:12]],
        "named_row_count": len(named_rows),
        "buttons": [n["name"] for n in buttons[:14]],
        "search_candidates": [{"type": n["type"], "name": n["name"], "id": n["id"]} for n in search[:6]],
        "send_candidates": [n["name"] for n in sends[:4]],
        "screenshot": shot if shot_ok else "",
    }


def _title(ctrl) -> str:
    try:
        return ctrl.window_text() or ""
    except Exception:
        return ""


# ---------------------------------------------------------------- the stand-in window
def standin():
    """Draw a chat window shaped like the real thing, and answer with its handle."""
    from PySide6.QtWidgets import (QApplication, QLineEdit, QListWidget, QPushButton,
                                   QVBoxLayout, QWidget, QLabel)

    app = QApplication.instance() or QApplication(sys.argv)
    win = QWidget()
    win.setWindowTitle("Nyxel chat stand-in")
    win.resize(420, 520)
    lay = QVBoxLayout(win)
    lay.addWidget(QLabel("المحادثات"))
    search = QLineEdit()
    search.setObjectName("search")
    search.setPlaceholderText("ابحث عن اسم")
    lay.addWidget(search)
    rows = QListWidget()
    rows.setObjectName("results")
    for name in ("ساره", "ساري", "مريم"):
        rows.addItem(name)
    lay.addWidget(rows)
    body = QLineEdit()
    body.setObjectName("message")
    body.setPlaceholderText("اكتب الرسالة")
    lay.addWidget(body)
    send = QPushButton("إرسال")
    send.setObjectName("send")
    lay.addWidget(send)

    def on_send():
        with open(os.path.join(OUT, "standin-sent.txt"), "a", encoding="utf-8") as f:
            f.write(f"{rows.currentItem().text() if rows.currentItem() else ''}\t{body.text()}\n")

    send.clicked.connect(on_send)
    win.show()
    for _ in range(20):
        app.processEvents()
        time.sleep(0.05)
    return app, win


# ---------------------------------------------------------------- the real app
CANDIDATES = [
    ("telegram", [r"C:\Program Files\Telegram Desktop\Telegram.exe",
                  r"C:\Users\%USERNAME%\AppData\Roaming\Telegram Desktop\Telegram.exe"]),
    ("whatsapp", [r"C:\Program Files\WindowsApps",
                  r"C:\Users\%USERNAME%\AppData\Local\WhatsApp\WhatsApp.exe"]),
]


def launch_real():
    """Start an installed messaging app, or say which ones were not found."""
    found, tried = {}, []
    for name, paths in CANDIDATES:
        for p in paths:
            p = os.path.expandvars(p)
            if os.path.isfile(p):
                found[name] = p
                break
    # the Start Menu is where an installer that is not a plain exe puts its shortcut
    start = [os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                          r"Microsoft\Windows\Start Menu\Programs"),
             os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
    for root in start:
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                low = f.lower()
                if low.endswith(".lnk") and ("telegram" in low or "whatsapp" in low):
                    key = "telegram" if "telegram" in low else "whatsapp"
                    found.setdefault(key, os.path.join(dirpath, f))
    for name, path in found.items():
        try:
            proc = subprocess.Popen([path] if path.lower().endswith(".exe") else ["cmd", "/c", "start", "", path])
            tried.append({"app": name, "path": path, "pid": proc.pid})
        except Exception as exc:
            tried.append({"app": name, "path": path, "error": f"{type(exc).__name__}: {exc}"})
    return found, tried


def main() -> int:
    report: dict = {"out": os.path.abspath(OUT), "windows": {}}

    # A. the stand-in, in this process
    app = win = None
    try:
        app, win = standin()
        from pywinauto import Application
        pid = os.getpid()
        a = Application(backend="uia").connect(process=pid, timeout=20)
        ctrl = None
        for w in a.windows():
            if "stand-in" in (w.window_text() or ""):
                ctrl = w
                break
        if ctrl is None:
            report["windows"]["standin"] = {"error": "window drawn but not found by UIA",
                                            "windows": [w.window_text() for w in a.windows()]}
        else:
            report["windows"]["standin"] = measure(ctrl, os.path.join(OUT, "standin.png"))
    except Exception as exc:
        report["windows"]["standin"] = {"error": f"{type(exc).__name__}: {exc}"}

    # B. a real app, if one is installed
    found, tried = launch_real()
    report["installed"] = sorted(found)
    report["launched"] = tried
    if found:
        time.sleep(25)   # an app that has never run before takes its time on first start
        try:
            from pywinauto import Desktop
            desk = Desktop(backend="uia")
            picked = []
            for w in desk.windows():
                t = (_title(w) or "").lower()
                if "telegram" in t or "whatsapp" in t:
                    picked.append(w)
            if not picked:
                report["windows"]["real"] = {"error": "no window titled telegram or whatsapp",
                                             "seen": [_title(w) for w in desk.windows()][:20]}
            else:
                report["windows"]["real"] = {
                    "each": [measure(w, os.path.join(OUT, f"real-{i}.png"))
                             for i, w in enumerate(picked[:2])]
                }
        except Exception as exc:
            report["windows"]["real"] = {"error": f"{type(exc).__name__}: {exc}"}

    path = os.path.join(OUT, "probe-chat.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2)[:6000])
    print("wrote", path)

    if app is not None and win is not None:
        win.close()
        app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
