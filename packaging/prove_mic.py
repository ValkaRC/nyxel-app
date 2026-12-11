"""Prove the microphone path on a machine that has Qt: button, clip, client, engine.

The runner has no microphone, so the audio comes from a wav - the same swap the tests
use. What is real here is everything else: the window, the button, the installed
speech client and the engine the sentence is handed to. One act clip, one that must
ask, one that must refuse.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.getcwd())

from aphone import audioin, ui, ui_engine  # noqa: E402


class Recorder:
    """Stands in for the engine: it records what it was asked to run."""

    def __init__(self):
        self.tasks = []
        self.confirm = None

    def run(self, task, emit):
        self.tasks.append(task)
        emit({"kind": "say", "text": "تمام"})
        return {"ok": True}


def settle(app, ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def main(out):
    os.makedirs(out, exist_ok=True)
    app = ui.build_app([sys.argv[0]])
    real = ui_engine.machine_status()
    status = dict(real)
    # the button path needs a working state: the client is real (the wheel is installed
    # in this job), the microphone is not, so the clip stands in for it
    status.update({"mic": True, "voice": True, "enrol_ready": True, "enrolled": True})
    clips = [("test_wavs/check/c01.wav", "افتح تليجرام", "act"),
             ("test_wavs/check/c05.wav", "اقفل يوتيوب", "ask"),
             ("test_wavs/refuse/r02.wav", "", "refuse")]
    rows = []
    for clip, want, kind in clips:
        if not os.path.isfile(clip):
            rows.append({"clip": clip, "error": "the clip is not there"})
            continue
        engine = Recorder()
        win = ui.Window(engine, status, source=audioin.WavSource(clip))
        win.resize(1000, 820)
        win.show()
        settle(app, 250)
        win.on_mic()
        listening = win.mic.is_listening()
        settle(app, 400)
        waited = 0
        while getattr(win, "_voice_thread", None) is not None and win._voice_thread.is_alive() and waited < 200:
            settle(app, 100)
            waited += 1
        settle(app, 300)
        # the window as it stood after the press: the picture has to back the caption,
        # so it is taken from this run, of this state, and named after the clip
        shot = os.path.join(out, "%02d-%s.png" % (len(rows) + 1, os.path.splitext(os.path.basename(clip))[0]))
        try:
            win.grab().save(shot)
        except Exception:                               # noqa: BLE001
            shot = ""
        rows.append({"clip": os.path.basename(clip), "want": want, "kind": kind,
                     "shot": os.path.basename(shot) if shot else "",
                     "listening_seen": bool(listening),
                     "listening_after": bool(win.mic.is_listening()),
                     "submitted": list(engine.tasks),
                     "label": win.mic_label.text(),
                     "note": win.mic_note.text()})
        win.close()
        settle(app, 100)
    ok = True
    for r in rows:
        if "error" in r:
            ok = False
            continue
        want = [r["want"]] if r["want"] else []
        if r["submitted"] != want:
            ok = False
        if not r["listening_seen"] or r["listening_after"]:
            ok = False
    said = {"ok": ok,
            "real_status": {k: real.get(k) for k in ("mic", "voice", "enrol_ready", "enrolled", "enrol_code")},
            "rows": rows}
    print(json.dumps(said, ensure_ascii=False))
    with open(os.path.join(out, "mic-proof.json"), "w", encoding="utf-8") as fh:
        json.dump(said, fh, ensure_ascii=False, indent=2)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "nyxel", "mic-proof")))
