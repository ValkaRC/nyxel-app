"""Run the enrolment flow and photograph it.

The window, the states, the ordering, the refusals, the score and the handoff
are the real code in aphone/ui.py and aphone/enrol.py.

Three ways it can run, and it says which one it used in `enrol-shots.json`
beside the pictures:

  real client, real microphone   the speech layer is installed and there is a
                                 microphone: the flow is real end to end and the
                                 score is the client's own held-out number;
  real client, --wavs DIR        the speech layer is installed and a folder of
                                 wavs stands in for the microphone, one per
                                 line: the client still judges, still refuses,
                                 still scores, so the score is still real;
  stand-in                       neither: the four calls answer with the
                                 documented shapes and a made-up score, and the
                                 pictures show the flow, not a result.

    QT_QPA_PLATFORM=offscreen python enrol_shots.py out\\enrol-shots
    QT_QPA_PLATFORM=offscreen python enrol_shots.py out\\enrol-shots --wavs samples
"""
from __future__ import annotations

import json
import os
import sys
import time

from PySide6.QtWidgets import QApplication

from aphone import enrol, ui

ENROL_LINES = [
    "افتح كروم", "افتح وورد", "افتح الحاسبة", "افتح الملفات", "اقفل التطبيق",
    "صور الشاشه", "اقفل الشاشه", "زود الصوت", "وطي الصوت", "افتح الاعدادات",
    "دور على الطقس", "افتح يوتيوب", "افتح الرسام", "اقفل كروم", "كلم محمد",
    "افتح المفكرة", "افتح اكسل", "ابعت رساله لساره", "دور على مطعم قريب",
    "افتح الواتساب",
]
CHECK_LINES = [
    "افتح تليجرام", "افتح سبوتيفاي", "افتح فيسبوك", "افتح انستجرام", "اقفل يوتيوب",
    "اقفل المفكرة", "افتح المعرض", "اقفل الحاسبة", "افتح الخرايط",
    "دور على اخبار النهارده", "كلم ماما", "ابعت رساله لبابا", "افتح في اس كود",
    "افتح المتصفح", "علي الصوت", "افتح جهات الاتصال", "اقفل الرسام",
    "دور على افضل لابتوب", "افتح الكاميرا", "اقفل الاعدادات",
]
PROMPTS = ENROL_LINES + CHECK_LINES


class FakeMic:
    """Answers instantly except for the one call we want to photograph."""

    def __init__(self):
        self.slow_once = True

    def record(self, seconds: float = 8.0):
        if self.slow_once:
            self.slow_once = False
            time.sleep(1.1)          # long enough to see the recording state
        return enrol.Clip(True, wav="/tmp/fake-clip.wav", seconds=2.4)


class WavMic:
    """A recorder that hands the real client real recordings, in order."""

    def __init__(self, folder):
        self.files = sorted(os.path.join(folder, n) for n in os.listdir(folder)
                            if n.lower().endswith(".wav"))
        self.i = 0

    def record(self, seconds: float = 8.0):
        if not self.files:
            return enrol.Clip(False, message="مفيش تسجيلات في الفولدر.")
        path = self.files[min(self.i, len(self.files) - 1)]
        self.i += 1
        return enrol.Clip(True, wav=path, seconds=8.0)


class FakeClient:
    """The four documented calls, with one refusal so the refusal state is real."""

    def __init__(self, refuse_at=4):
        self.index = 0
        self.calls = 0
        self.refuse_at = refuse_at

    def start(self):
        return {"session_id": "s-1", "prompts": list(PROMPTS), "count": len(PROMPTS),
                "enrol_count": 20, "check_count": 20, "target_seconds": 80}

    def add(self, session_id, wav_path):
        self.calls += 1
        if self.calls == self.refuse_at:
            return {"accepted": False, "reason": "too_quiet",
                    "message": "صوتك واطي، اتكلم أعلى شوية.",
                    "index": self.index, "remaining": len(PROMPTS) - self.index}
        self.index += 1
        return {"accepted": True, "index": self.index,
                "remaining": len(PROMPTS) - self.index,
                "phase": "enrol" if self.index < 20 else "check",
                "prompt": PROMPTS[min(self.index, len(PROMPTS) - 1)]}

    def finish(self, session_id):
        time.sleep(4.0)                  # the real one takes about 26 seconds
        return {"ok": True, "model_path": "models/voice.bin", "clips_used": 40,
                "adapted_layers": 12, "seconds": 214, "rejected": 1,
                "held_out": {"n": 20, "action_accuracy": 0.95, "precision": 0.9,
                             "coverage": 0.8, "abstention_rate": 0.1,
                             "per_command": [
                                 {"said": "كلم ماما", "heard": "كلم مامي",
                                  "acted": "", "correct": False},
                                 {"said": "افتح جهاز الاتصال", "heard": "افتح جهات الاتصال",
                                  "acted": "", "correct": True},
                             ]}}

    def abort(self, session_id):
        return {"ok": True}


def settle(app, ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def grab(win, out, name):
    settle(QApplication.instance(), 220)
    path = os.path.join(out, name)
    win.grab().save(path, "PNG")
    print(path)
    return path


def _voice_runner():
    """The client, on the model the enrolment just finished. Raises if it cannot be built."""
    from ar_eg_voice.enrolment import HELD_OUT, PROMPTS
    from ar_eg_voice.runtime import CommandRunner
    from aphone import ui_engine

    runner = CommandRunner(ui_engine.base_checkpoint(), ui_engine.voice_dir(), backend="onnx")
    return runner, list(PROMPTS) + list(HELD_OUT)


def forty_report(wavs, note):
    """The forty, through the client, including the ones that now ask instead of acting.

    The score the window shows is the enrolment session's own; this is what the live
    client says about the same clips once the model is adapted. They are reported side
    by side rather than merged, because they answer different questions.
    """
    man = os.path.join(wavs, "manifest.json")
    if not wavs or not os.path.isfile(man):
        note["forty"] = {"why": "مفيش manifest في الـ wavs"}
        return
    try:
        with open(man, encoding="utf-8") as fh:
            files = json.load(fh).get("files", [])
        runner, phrases = _voice_runner()
        rows = []
        for f in files:
            path = os.path.join(wavs, f.get("file", ""))
            if not os.path.isfile(path):
                continue
            got = runner.listen(path, phrases)
            rows.append({"file": f.get("file", ""), "text": f.get("text", ""),
                         "heard": got.get("heard"), "act": got.get("act"),
                         "needs_confirm": got.get("needs_confirm"),
                         "margin": got.get("margin"),
                         "right": got.get("heard") == f.get("text")})
        confirm = [r["file"] for r in rows if r["needs_confirm"]]
        refused = [r["file"] for r in rows if not r["act"] and not r["needs_confirm"]]
        note["forty"] = rows
        note["forty_summary"] = {"n": len(rows),
                                 "heard_right": sum(1 for r in rows if r["right"]),
                                 "acted": sum(1 for r in rows if r["act"]),
                                 "needs_confirm": confirm,
                                 "refused": refused}
        print("forty:", note["forty_summary"])
    except Exception as exc:                            # noqa: BLE001
        note["forty"] = {"why": f"{type(exc).__name__}: {exc}"}
        print("forty: could not run", type(exc).__name__, exc)


def refusal_report(wavs, note):
    """What the four clips that are not commands actually did, kept apart from the forty.

    They are not in the score and must never be: a refusal clip has no right answer to
    be right about, and folding one into an accuracy number would make the number mean
    something else. Each is reported by name, with what the client heard and whether it
    would have acted.
    """
    folder = os.path.join(wavs, "refuse") if wavs else ""
    if not folder or not os.path.isdir(folder):
        note["refusals"] = {"why": "مفيش مجلد refuse في الـ wavs"}
        print("refusals: no refuse folder in", wavs)
        return
    expected = {}
    man = os.path.join(folder, "manifest.json")
    if os.path.isfile(man):
        try:
            with open(man, encoding="utf-8") as fh:
                for row in json.load(fh):
                    expected[os.path.basename(row.get("file", ""))] = row
        except Exception as exc:                        # noqa: BLE001
            note["refusals"] = {"why": f"manifest: {type(exc).__name__}: {exc}"}
    try:
        runner, phrases = _voice_runner()
        rows = []
        for name in sorted(os.listdir(folder)):
            if not name.lower().endswith(".wav"):
                continue
            got = runner.listen(os.path.join(folder, name), phrases)
            want = expected.get(name, {})
            rows.append({"file": name,
                         "text": want.get("text", ""),
                         "expected_act": want.get("act"),
                         "heard": got.get("heard"),
                         "act": got.get("act"),
                         "needs_confirm": got.get("needs_confirm"),
                         "margin": got.get("margin"),
                         "margin_known": got.get("margin_known", True)})
            print("refuse", name, "heard=", got.get("heard"), "act=", got.get("act"),
                  "margin=", got.get("margin"), "expected act=", want.get("act"))
        note["refusals"] = rows
    except Exception as exc:                            # noqa: BLE001
        note["refusals"] = {"why": f"{type(exc).__name__}: {exc}"}
        print("refusals: could not run", type(exc).__name__, exc)


def main(out, wavs=""):
    os.makedirs(out, exist_ok=True)
    app = ui.build_app([sys.argv[0]])

    from aphone import ui_engine
    real, why = ui_engine.voice_enrolment()
    if real is None and not os.environ.get("NYXEL_ALLOW_STANDIN"):
        # no voice folder and no stand-in: photograph the window as it really opens, say
        # plainly that nothing was measured, and score nothing. A stand-in score is the
        # one number that must never reach a person.
        status = ui_engine.machine_status()
        win = ui.Window(FakeEngine(), status)
        win.resize(1000, 820)
        win.show()
        settle(app, 400)
        grab(win, out, "01-first-launch.png")
        said = {"score_source": "not measured",
                "why": why or "no voice folder on this machine",
                "voice_state": ui_engine.voice_state(status),
                "sentence": ui_engine.voice_sentence(status),
                "score": None}
        win.close()
        with open(os.path.join(out, "enrol-shots.json"), "w", encoding="utf-8") as fh:
            json.dump(said, fh, ensure_ascii=False, indent=2)
        print("NOT MEASURED:", json.dumps(said, ensure_ascii=False))
        return
    note = {"score_source": "stand-in", "why": why or "no speech layer",
            "checkpoint": ui_engine.base_checkpoint(), "workdir": ui_engine.voice_dir()}
    if real is not None:
        enrol.configure(client=real)
        if wavs:
            enrol.Microphone = WavMic(wavs)
            note["score_source"] = "real client, wav folder"
        else:
            note["score_source"] = "real client, microphone"
    else:
        # nothing to be real about: the flow is photographed, the score is not a result
        enrol.configure(FakeClient())
        enrol.Microphone = FakeMic

    # the score the screen is about to show, kept so the note can say what it was
    shown = {}

    def spy(self, sc):
        shown["score"] = sc
        return orig_show_score(self, sc)
    orig_show_score = enrol.Screen.show_score
    enrol.Screen.show_score = spy

    status = {"model": True, "model_file": "nyxel-ar-q4_k_m.gguf", "model_error": "",
              "mic": True, "mic_why": "", "voice": True, "voice_why": "",
              "enrolled": False, "enrol_ready": True, "enrol_why": "",
              "voice_dir": "/tmp/voice", "root": "/tmp"}
    win = ui.Window(FakeEngine(), status)
    win.resize(1000, 820)
    win.show()
    settle(app, 400)
    grab(win, out, "01-first-launch.png")

    win.open_enrolment()
    scr = win.enrol_screen
    settle(app, 300)
    grab(win, out, "02-read.png")

    scr.begin()
    settle(app, 450)
    grab(win, out, "03-recording.png")
    while scr.busy:
        settle(app, 60)
    settle(app, 200)
    grab(win, out, "04-accepted-next-line.png")

    # three more presses: the fourth is refused by the stand-in, and the real client
    # refuses nothing, so this picture only means something on the stand-in
    if note.get("score_source", "").startswith("stand-in"):
        for _ in range(3):
            scr.begin()
            while scr.busy:
                settle(app, 60)
            settle(app, 150)
    else:
        scr.begin()
        while scr.busy:
            settle(app, 60)
        settle(app, 150)
    grab(win, out, "05-refused.png")

    # the rest of the forty, quickly, without pictures in between
    guard = 0
    while scr.session is not None and not scr.session.complete() and guard < 60:
        guard += 1
        scr.begin()
        while scr.busy:
            settle(app, 30)
    settle(app, 200)
    grab(win, out, "06-done.png")

    scr.begin_finish()
    # the real finish() takes about 26 seconds; the stand-in takes four, so the
    # working state can be photographed rather than described
    settle(app, 2300)
    grab(win, out, "09-finishing.png")
    while scr.busy:
        settle(app, 60)
    settle(app, 250)
    grab(win, out, "07-score.png")

    # the band the client computes from the twenty clips it never trains on
    fit = {}
    try:
        got = getattr(scr.session, "finished", None) or {}
        if isinstance(got, dict):
            fit = got.get("voice_fit") or {}
    except Exception:                                   # noqa: BLE001
        fit = {}
    note["band"] = fit.get("band") if isinstance(fit, dict) else ""
    print("band:", note["band"])

    sc = shown.get("score")
    note["score"] = ({"right": sc.right, "total": sc.total,
                      "misses": [m.said for m in sc.misses]} if sc else None)

    # the four clips that are not commands, reported on their own and never in the score,
    # and the forty through the live client so the ones that now ask can be named
    refusal_report(wavs, note)
    forty_report(wavs, note)

    # the handoff: the window comes back with the voice set up and the invitation gone
    win.close_enrolment(True)
    settle(app, 300)
    grab(win, out, "08-after-enrolment.png")
    win.close()
    with open(os.path.join(out, "enrol-shots.json"), "w", encoding="utf-8") as fh:
        json.dump(note, fh, ensure_ascii=False, indent=2)
    print(json.dumps(note, ensure_ascii=False))


class FakeEngine:
    """The window only needs an object with run(); nothing here runs a task."""

    def run(self, task, emit):
        emit({"kind": "say", "text": "مش محتاجين أمر هنا."})
        return {"ok": True}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    wavs = ""
    if "--wavs" in sys.argv:
        i = sys.argv.index("--wavs")
        wavs = sys.argv[i + 1] if len(sys.argv) > i + 1 else ""
        args = [a for a in args if a != wavs]
    main(args[0] if args else os.path.join("out", "enrol-shots"), wavs)
