"""The window with no planner model: it opens, it acts, and it downloads nothing.

The first double-click used to run the installer, which pulls gigabytes before it ever
shows a prompt. That was a defect: the program opens and does its direct commands with no
planner at all, so the download is a choice and not a prerequisite. This proof runs the
frozen build on a machine with no .gguf anywhere in it and checks, in order:

  1. the window opens, and its own line says the model is missing
  2. a typed order opens Notepad
  3. a spoken order reaches the question, and a no leaves Notepad where it was
  4. no model file appeared, and nothing opened a network connection

Every check is on the real window and the real engine. A build that needs a model to open
fails here, and so does one that quietly starts downloading.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

CLIP = os.path.join("test_wavs", "check", "c06.wav")     # «اقفل المفكرة»
OPEN_ORDER = "افتح المفكرة"


def _ggufs(root: str) -> list:
    """Every planner model file in the build, wherever it landed."""
    out = []
    for base, _dirs, files in os.walk(root):
        for n in files:
            if n.endswith(".gguf"):
                out.append(os.path.relpath(os.path.join(base, n), root))
    return out


def _tree_bytes(root: str) -> int:
    total = 0
    for base, _dirs, files in os.walk(root):
        for n in files:
            try:
                total += os.path.getsize(os.path.join(base, n))
            except OSError:
                pass
    return total


def main(out_dir: str = "window-proof") -> int:
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".json") or f.endswith(".png"):
            os.remove(os.path.join(out_dir, f))

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QPushButton

    from . import audioin, closer, ui, ui_engine
    from .proof_video import settle

    app = QApplication.instance() or QApplication(sys.argv[:1])
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    checks: list = []

    def check(name: str, cond, detail: str = "") -> bool:
        checks.append({"check": name, "ok": bool(cond), "detail": detail})
        print(("ok   " if cond else "FAIL ") + name + (("  " + detail) if detail else ""),
              flush=True)
        return bool(cond)

    before_gguf = _ggufs(root)
    before_bytes = _tree_bytes(root)
    check("no planner model in the build folder", not before_gguf, str(before_gguf[:3]))

    # a connection attempt during this proof is a failure, and it is caught rather than
    # assumed absent: the spy raises, so a build that downloads fails loudly here
    opened: list = []
    real_urlopen = urllib.request.urlopen

    def spy(url, *a, **k):
        opened.append(str(getattr(url, "full_url", url)))
        raise RuntimeError("the window tried to open a network connection")

    urllib.request.urlopen = spy
    win = None
    try:
        status = dict(ui_engine.machine_status())
        status.update({"mic": True, "voice": True, "enrol_ready": True, "enrolled": True})
        engine = ui_engine.Engine()
        source = audioin.WavSource(CLIP) if os.path.isfile(CLIP) else None
        win = ui.Window(engine, status, source=source)
        win.resize(1000, 820)
        win.show()
        settle(app, 600)

        check("the window opens with no planner", bool(win.isVisible()))
        check("the shipped ask waits a minute, not the demo's six seconds",
              float(win.answer_deadline) >= 60.0, str(win.answer_deadline))
        said = win.model_line.text() or ""
        check("and its own line says the model is missing",
              "الموديل" in said and win.model_line.isVisible(), said.replace("\n", " | ")[:90])
        try:
            win.grab().save(os.path.join(out_dir, "01-window-no-model.png"))
        except Exception:                                # noqa: BLE001
            pass

        # --- a typed order, with no model anywhere
        had = len(closer.targets("notepad.exe"))
        win.field.setText(OPEN_ORDER)
        win.submit()
        deadline = time.time() + 90
        while win.busy and time.time() < deadline:
            app.processEvents()
            time.sleep(0.01)
        settle(app, 900)
        after = len(closer.targets("notepad.exe"))
        check("a typed order opens Notepad, with no model", after > had, f"{had} -> {after}")
        try:
            win.grab().save(os.path.join(out_dir, "02-typed-order.png"))
        except Exception:                                # noqa: BLE001
            pass

        # --- a spoken order, and the question, answered no
        seen = {"dialog": False, "clicked": ""}

        def look():
            if seen["clicked"]:
                return
            dlg = win.findChild(ui.ConfirmDialog)
            if dlg is None or not dlg.isVisible():
                return
            seen["dialog"] = True
            try:
                dlg.grab().save(os.path.join(out_dir, "03-the-question.png"))
            except Exception:                            # noqa: BLE001
                pass
            for b in dlg.findChildren(QPushButton):
                if b.text().strip() == "لأ، وقّف":
                    seen["clicked"] = b.text().strip()
                    b.click()
                    return

        poll = QTimer()
        poll.setInterval(100)
        poll.timeout.connect(look)
        poll.start()
        win.on_mic()
        started = time.time()
        while time.time() - started < 150:
            app.processEvents()
            time.sleep(0.01)
            busy = getattr(win, "_voice_thread", None) is not None and \
                win._voice_thread.is_alive()
            if seen["clicked"] and not busy and not win.busy:
                break
        settle(app, 700)
        poll.stop()

        check("a spoken order reaches the question", seen["dialog"], seen["clicked"])
        still = len(closer.targets("notepad.exe"))
        check("and a no leaves Notepad where it was", still >= after and still > 0,
              f"{after} -> {still}")

        # --- the same question with the audio broken: it must stay, and the button must
        # answer it. A guard that disappears when the microphone fails is worse than one
        # that never listened, because he cannot tell whether the action happened.
        broken = {"seen": False, "text": "", "stayed": False, "clicked": ""}
        win.status["mic"] = False
        answer = {}

        def do_ask():
            answer["ok"] = win.ask("close", "هقفل المفكرة", "close")

        def watch():
            # a timer, not a loop: the ask runs its own modal event loop, and only a timer
            # fires inside it. A while loop around processEvents() never gets control back
            # while the question is up, which is how this segment hung for minutes.
            dlg = win.findChild(ui.ConfirmDialog)
            if dlg is None or not dlg.isVisible():
                return
            broken["seen"] = True
            broken["text"] = dlg.what.text()
            if time.time() - began > 6 and not broken["clicked"]:
                broken["stayed"] = True
                for b in dlg.findChildren(QPushButton):
                    if b.text().strip() == "لأ، وقّف":
                        broken["clicked"] = b.text().strip()
                        b.click()
                        return

        began = time.time()
        watcher = QTimer()
        watcher.setInterval(100)
        watcher.timeout.connect(watch)
        watcher.start()
        QTimer.singleShot(0, do_ask)
        while "ok" not in answer and time.time() - began < 40:
            app.processEvents()
            time.sleep(0.01)
        watcher.stop()
        win.status["mic"] = True
        check("a question whose listen failed stays on screen past six seconds",
              broken["seen"] and broken["stayed"], str(broken))
        check("and it says it could not hear him",
              "مقدرتش أسمعك" in broken["text"], broken["text"])
        check("the button still answers it, and the answer is no",
              broken["clicked"] != "" and answer.get("ok") is False,
              f"{broken['clicked']} -> {answer.get('ok')}")
        try:
            win.grab().save(os.path.join(out_dir, "05-broken-audio-stays.png"))
        except Exception:                                # noqa: BLE001
            pass
        try:
            win.grab().save(os.path.join(out_dir, "04-after-the-no.png"))
        except Exception:                                # noqa: BLE001
            pass
    finally:
        urllib.request.urlopen = real_urlopen

    after_gguf = _ggufs(root)
    after_bytes = _tree_bytes(root)
    grew = after_bytes - before_bytes
    check("no model file appeared", not after_gguf, str(after_gguf[:3]))
    check("nothing opened a network connection", not opened, str(opened[:3]))
    check("the folder did not grow by a download", grew < 40 * (1 << 20), f"{grew} bytes")

    spoken = list(getattr(win, "spoken", []) or [])
    report = {
        "proof": "window-with-no-planner",
        "clip": os.path.basename(CLIP),
        "order": OPEN_ORDER,
        "checks": checks,
        "passed": sum(1 for c in checks if c["ok"]),
        "failed": [c["check"] for c in checks if not c["ok"]],
        "grew_bytes": grew,
        "speech": {"available": bool(getattr(win, "speech_ok", False)), "spoken": spoken},
    }
    with open(os.path.join(out_dir, "window-proof.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    try:
        if win is not None:
            win.close()
    except Exception:                                    # noqa: BLE001
        pass
    print(json.dumps({k: report[k] for k in ("passed", "failed", "grew_bytes")},
                     ensure_ascii=False), flush=True)
    return 0 if not report["failed"] else 1
