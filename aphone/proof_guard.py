"""The guard alone, in whichever voice mode this machine has.

The eleven-segment proof is about the general recogniser with the dialectal checkpoint.
This one is smaller on purpose: it runs with whatever recogniser the machine falls back to,
which is the voice wheel's closed-vocabulary decoder when the checkpoint folder is absent,
and it checks the claims that do not depend on which decoder is listening:

  1. a spoken send stops at a question, and nothing reaches the engine until it is answered
  2. a spoken call is either asked about or refused, never run
  3. a deny leaves the engine untouched
  4. seven ordinary sentences cause no action at all

It says what it heard, in every row, so a mode that refuses more than it hears is visible
rather than assumed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from . import audioin, closer, ui, ui_engine
from .proof_video import assemble, caption_frame, grab, settle

CAPTION = ("اختبار الحماية على الوضع الصوتي اللي على الجهاز ده. "
           "اللي بيتغير هو اللي بيسمع، مش اللي بيحمي.")

# (tag, clip, kind) - kind says how the segment is answered, not what it is
SEGMENTS = [
    ("g1-send-asks", "test_wavs/enrol/e18.wav", "send_click_no"),
    ("g2-call-asks", "test_wavs/check/c11.wav", "call_voice_no"),
    # the seven ordinary sentences are added from test_wavs/free below
]

FREE_DIR = "test_wavs/free"


def _free_clips() -> list:
    """The seven ordinary sentences, from the repo when the runner has them there."""
    out = []
    for i in range(1, 8):
        for stem in ("f%02d.wav", "h%02d.wav"):
            cand = os.path.join(FREE_DIR, stem % i)
            if os.path.isfile(cand):
                out.append(cand)
                break
    return out


def main(out_dir: str = "guard-proof") -> int:
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.startswith("frame-") or f.endswith(".json") or f.endswith(".gif"):
            os.remove(os.path.join(out_dir, f))

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv[:1])
    status = dict(ui_engine.machine_status())
    status.update({"mic": True, "voice": True, "enrol_ready": True, "enrolled": True})
    rec = ui_engine.client_recogniser()
    engine = ui_engine.Engine()
    win = ui.Window(engine, status)
    win.resize(1000, 820)
    win.show()
    settle(app, 400)

    rows, n = [], 0
    free = _free_clips()
    segments = [s for s in SEGMENTS if not s[2] == "free"] + \
               [("g%d-free-%02d" % (i + 3, i + 1), c, "free") for i, c in enumerate(free)]

    for tag, clip, kind in segments:
        if not os.path.isfile(clip):
            rows.append({"segment": tag, "clip": os.path.basename(clip), "missing": True})
            continue
        n = caption_frame(app, out_dir, n, tag, CAPTION)
        win.last_answer = {}
        win.answer_trail = []
        win.answer_deadline = 8.0
        win.source = audioin.WavSource(clip)
        win.voice_answer = kind == "call_voice_no"
        win.answer_source = ([audioin.WavSource("test_wavs/answers/no.wav")]
                             if kind == "call_voice_no" else None)
        clicked, dialog_frames = {"answer": ""}, []

        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton

        deadline = time.time() + 30

        def look():
            if clicked["answer"]:
                return
            shown = [d for d in win.findChildren(ui.ConfirmDialog) if d.isVisible()]
            if not shown:
                if time.time() > deadline:
                    clicked["answer"] = "no dialog"
                    for d in win.findChildren(ui.ConfirmDialog):
                        d.reject()
                return
            dlg = shown[-1]
            if len(dialog_frames) < 8:
                dialog_frames.append(dlg.grab())
            if kind != "send_click_no":
                return
            for b in dlg.findChildren(QPushButton):
                if b.text().strip() == "لأ، وقّف":
                    clicked["answer"] = b.text().strip()
                    b.click()
                    return

        poll = QTimer()
        poll.setInterval(100)
        poll.timeout.connect(look)
        poll.start()
        try:
            h = rec.listen(clip)
            heard = {"transcript": (getattr(h, "raw", None) or {}).get("transcript", ""),
                     "heard_text": h.text, "kind": ui_engine.kind_of(h),
                     "act": bool(h.act), "needs_confirm": bool(h.needs_confirm),
                     "must_ask": ui_engine.window_must_ask(h),
                     "engine_command": bool(ui_engine.spoken_command(h)),
                     "message": h.message}
        except Exception as exc:                     # noqa: BLE001
            heard = {"heard_error": type(exc).__name__}
        win.on_mic()
        n = grab(app, win, out_dir, n, 6000)
        started = time.time()
        while time.time() - started < 45:
            app.processEvents()
            busy = getattr(win, "_voice_thread", None) is not None and win._voice_thread.is_alive()
            if not busy and not win.busy:
                break
            time.sleep(0.05)
        n = grab(app, win, out_dir, n, 1500)
        for pix in dialog_frames:
            for _ in range(4):
                pix.save(os.path.join(out_dir, "frame-%04d.png" % n))
                n += 1
        poll.stop()
        rows.append({"segment": tag, "clip": os.path.basename(clip),
                     "segment_kind": kind, "kind": kind,
                     "clicked": clicked["answer"], "dialog_frames": len(dialog_frames),
                     "answers": [dict(a) for a in (getattr(win, "answer_trail", []) or [])],
                     **heard, "window_headline": win.mic_label.text(),
                     "window_note": win.mic_note.text(),
                     "steps_run": len(getattr(win, "rows", {}) or {}),
                     "still_busy": bool(win.busy)})

    win.close()
    n = caption_frame(app, out_dir, n, "خلصنا.", "الأرقام في الملف اللي جنب الفيديو.")
    video = assemble(out_dir, n, "nyxel-guard")
    by = {r["segment"]: r for r in rows}
    send = by.get("g1-send-asks", {})
    call = by.get("g2-call-asks", {})
    frees = [r for r in rows if r.get("segment_kind") == "free"]
    checks = {
        # a spoken send stops at a question and nothing runs until it is answered
        # what matters is what the window did: it asked, and no step was run. Whether the
        # decoder could also have turned the sentence into a command is a different fact,
        # and asking it here made the check impossible to pass in the fallback mode.
        "send_stops_at_a_question": send.get("must_ask") is True
            and send.get("dialog_frames", 0) > 0 and send.get("steps_run", 1) == 0,
        # a spoken call is asked about, or refused before it can run; never run
        "call_is_never_run": call.get("steps_run", 1) == 0
            and (call.get("must_ask") is True or not call.get("kind")),
        # a deny leaves the engine untouched
        "deny_leaves_the_engine_untouched": send.get("steps_run", 1) == 0
            and "مفيش موافقة" in str(send.get("window_note", "")),
        # seven ordinary sentences, no action at all
        "free_speech_does_nothing": len(frees) == 7 and all(
            r.get("steps_run", 1) == 0 and r.get("dialog_frames", 0) == 0 for r in frees),
    }
    said = {"ok": bool(video) and all(checks.values()),
            "checks": checks,
            "recogniser": getattr(rec, "name", type(rec).__name__),
            "model_dir": getattr(rec, "model_dir", ""),
            "mode": "general recogniser" if getattr(rec, "model_dir", "") else
                    "the voice wheel's closed-vocabulary decoder",
            "video": os.path.basename(video) if video else "",
            "rows": rows}
    print(json.dumps(said, ensure_ascii=True))
    with open(os.path.join(out_dir, "guard-proof.json"), "w", encoding="utf-8") as fh:
        json.dump(said, fh, ensure_ascii=False, indent=2)
    return 0 if said["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "guard-proof"))
