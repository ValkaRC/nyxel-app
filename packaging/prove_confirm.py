"""Prove that the confirmation the window shows is one he can actually answer.

The engine asks before it closes a program. That question appears in this window as a
dialog with two real buttons. This drives the dialog on a real desktop twice: once
pressing «أيوة، اعملها», where Notepad must be gone afterwards, and once pressing
«لأ، وقّف», where Notepad must still be there. One JSON line either way, plus a
picture of the dialog itself.
"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.getcwd())

from aphone import audioin, closer, ui, ui_engine  # noqa: E402

CLIP = os.path.join("test_wavs", "check", "c06.wav")     # «اقفل المفكرة»


def settle(app, ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def start_notepad():
    proc = None
    if not closer.targets("notepad.exe"):
        proc = subprocess.Popen(["notepad.exe"])
        for _ in range(20):
            time.sleep(0.5)
            if closer.targets("notepad.exe"):
                break
    return proc, len(closer.targets("notepad.exe"))


def one_press(app, out_dir, answer, tag):
    """Press the microphone, answer the dialog, and report what the desktop did."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QPushButton

    proc, opened = start_notepad()
    status = dict(ui_engine.machine_status())
    status.update({"mic": True, "voice": True, "enrol_ready": True, "enrolled": True})
    engine = ui_engine.Engine()
    win = ui.Window(engine, status, source=audioin.WavSource(CLIP))
    win.resize(1000, 820)
    win.show()
    settle(app, 400)

    seen = {"dialog": False, "buttons": [], "clicked": "", "shot": ""}

    def look():
        if seen["clicked"]:
            return
        dlg = win.findChild(ui.ConfirmDialog)
        if dlg is None or not dlg.isVisible():
            return
        seen["dialog"] = True
        buttons = dlg.findChildren(QPushButton)
        seen["buttons"] = [b.text() for b in buttons]
        if not seen["shot"]:
            path = os.path.join(out_dir, f"{tag}-dialog.png")
            try:
                dlg.grab().save(path)
                seen["shot"] = os.path.basename(path)
            except Exception:                            # noqa: BLE001
                seen["shot"] = ""
        want = "أيوة، اعملها" if answer == "accept" else "لأ، وقّف"
        for b in buttons:
            if b.text().strip() == want:
                seen["clicked"] = b.text().strip()
                b.click()
                return

    poll = QTimer()
    poll.setInterval(100)
    poll.timeout.connect(look)
    poll.start()

    win.on_mic()
    started = time.time()
    while time.time() - started < 120:
        app.processEvents()
        time.sleep(0.01)
        busy = getattr(win, "_voice_thread", None) is not None and win._voice_thread.is_alive()
        if seen["clicked"] and not busy and not win.busy:
            break
    settle(app, 600)
    poll.stop()

    time.sleep(1.0)
    still = len(closer.targets("notepad.exe"))
    # the picture that has to differ between the two answers is the one taken after the
    # click, of the window and of the desktop: a dialog photographed before the answer
    # is the same picture twice, and proves nothing about what the answer did
    after = os.path.join(out_dir, f"{tag}-after.png")
    desktop = os.path.join(out_dir, f"{tag}-desktop.png")
    shot_after = shot_desktop = ""
    try:
        win.grab().save(after)
        shot_after = os.path.basename(after)
    except Exception:                                    # noqa: BLE001
        pass
    try:
        from PySide6.QtWidgets import QApplication
        QApplication.primaryScreen().grabWindow(0).save(desktop)
        shot_desktop = os.path.basename(desktop)
    except Exception:                                    # noqa: BLE001
        pass
    row = {"clip": os.path.basename(CLIP), "answer": answer, "opened": opened,
           "dialog_seen": seen["dialog"], "buttons": seen["buttons"],
           "clicked": seen["clicked"], "dialog_shot": seen["shot"],
           "after_shot": shot_after, "desktop_shot": shot_desktop,
           "still_open": still}
    win.close()
    settle(app, 200)
    if proc is not None and proc.poll() is None:
        proc.terminate()
    return row


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    app = ui.build_app([sys.argv[0]])
    rows = []
    for answer, tag in (("accept", "01-accept"), ("decline", "02-decline")):
        try:
            rows.append(one_press(app, out_dir, answer, tag))
        except Exception as exc:                         # noqa: BLE001
            rows.append({"answer": answer, "error": f"{type(exc).__name__}: {exc}"})
        # leave the desktop as we found it between presses
        for w in closer.targets("notepad.exe"):
            try:
                closer.close("notepad.exe")
            except Exception:                            # noqa: BLE001
                pass
            time.sleep(1.0)
    ok = True
    for r in rows:
        if r.get("error") or not r.get("dialog_seen"):
            ok = False
            continue
        if r["answer"] == "accept" and r.get("still_open") != 0:
            ok = False
        if r["answer"] == "decline" and r.get("still_open", 0) == 0:
            ok = False
    # and the two answers must not produce the same picture, or the picture is not
    # evidence of either one. Same rule as every other proof in this repo: a picture
    # that would look the same if the step had not run is not evidence.
    import hashlib
    prints = {}
    for r in rows:
        shot = r.get("after_shot") or ""
        path = os.path.join(out_dir, shot) if shot else ""
        prints[r.get("answer")] = (hashlib.md5(open(path, "rb").read()).hexdigest()
                                   if path and os.path.isfile(path) else "")
    distinct = len([v for v in prints.values() if v]) == len(prints) and \
        len(set(prints.values())) == len(prints)
    said = {"ok": bool(ok and distinct),
            "note": ("the dialog is the engine's own question, asked in this window; "
                     "accepting it must close Notepad, declining it must leave Notepad alone, "
                     "and the picture taken after each answer must differ from the other"),
            "after_shot_hashes": prints, "pictures_differ": distinct,
            "rows": rows}
    print(json.dumps(said, ensure_ascii=False))
    with open(os.path.join(out_dir, "confirm-proof.json"), "w", encoding="utf-8") as fh:
        json.dump(said, fh, ensure_ascii=False, indent=2)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "nyxel", "confirm-proof")))
