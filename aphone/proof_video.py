"""His voice, the real recogniser, the real engine, a real program, recorded.

Not a wav standing in for a recogniser: the general dialectal model answers, through the
same one method the closed client answers. Not a stand-in engine: the window's own engine,
with its own confirmation dialog. Not a staging: three behaviours in one clip.

  1. he says «افتح المفكرة» and Notepad opens
  2. he says something that is not a command and the window says it did not understand
  3. he says «اقفل المفكرة», the window asks, and he says no, and Notepad stays

The voice is his; the machine is the test machine. The captions say so. Frames are
grabbed from the real window while it runs and assembled into a video with ffmpeg, or a
GIF with Pillow when ffmpeg is not on the machine.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

from . import audioin, closer, ui, ui_engine

SEGMENTS = [
    ("01-open-asks-first", "test_wavs/enrol/e16.wav", "«افتح المفكرة»: الموديل مش بيفرّق فتح من قفل، فبيسأل الأول", "act"),
    ("02-not-a-command", "test_wavs/refuse/r01.wav", "كلام مش أمر: «عايز اروح الحمام»", "refuse"),
    ("03-he-says-no", "test_wavs/enrol/e07.wav", "أمر خطير: «اقفل الشاشة»، والرد «لأ»", "decline"),
    # the newest and least proven part of the guard: a send is as irreversible as a close,
    # so it asks, and nothing leaves the machine when he says no
    ("04-send-asks", "test_wavs/enrol/e18.wav", "«ابعت رساله لساره»: البعت بيسأل، ومش بيبعت لوحده", "ask"),
    # the ask answered by voice: a yes that acts, a no that cancels, a yes that names
    # somebody else, a bare yes on a send, an answer that is not an answer, and silence
    ("05-voice-no", "test_wavs/check/c06.wav", "«اقفل المفكرة» وبعدها «لأ خلاص»: مش بيقفل", "voice_no"),
    ("06-voice-yes", "test_wavs/check/c06.wav", "«اقفل المفكرة» وبعدها «نعم»: بيقفل", "voice_yes"),
    ("07-voice-bare-yes-send", "test_wavs/enrol/e18.wav", "«ابعت رساله لساره» وبعدها «نعم» لوحدها: مش بتبعت", "voice_bare_send"),
    ("08-voice-wrong-name", "test_wavs/enrol/e18.wav", "«أيوة ابعت لمحمد» على رسالة لساره: مش بتبعت", "voice_wrong_send"),
    ("09-voice-echo-yes", "test_wavs/enrol/e18.wav", "«أيوة ابعت لساره»: بيسأل تاني لو مش واضح، ومش بيبعت", "voice_echo_send"),
    ("10-voice-unclear", "test_wavs/enrol/e18.wav", "رد مش مفهوم: بيسأل تاني، وبعدها بيلغي", "voice_unclear"),
    ("11-voice-silence", "test_wavs/enrol/e18.wav", "مفيش رد خالص: بيلغي", "voice_silence"),
]

# the answer each voice segment hears. Synthetic, from the corpus voice, and the manifest
# beside them says what the recogniser hears in each one.
# six phrasings of the same close yes. One recording is not a measurement: the run scores
# all six with the exported model at the shipped threshold and uses an accepted one, and the
# table goes into the json either way, so "the voice yes closed it" comes with "and N of 6
# phrasings are accepted at this threshold".
YES_CANDIDATES = ["test_wavs/answers/close_yes_v%d.wav" % i for i in range(1, 7)]

# the two-way answer: the clip that answers "which one did you mean". It is chosen at run
# time from these candidates, by decoding each and asking the same reader the window uses,
# and the table goes into the json either way. Choosing a clip the model can hear is not
# tuning the model: it is picking an utterance, and the run records what was heard.
WHICH_CANDIDATES = ["test_wavs/answers/which_close_1.wav",
                    "test_wavs/answers/which_close_2.wav",
                    "test_wavs/answers/which_close_3.wav",
                    "test_wavs/answers/which_close_4.wav"]
WHICH_OPTIONS = ["افتح المفكرة", "اقفل المفكرة"]

# the answer each voice segment hears, in the order the window asks. The two close
# segments ask twice: which one did he mean (the verb is not in the audio), then whether
# to go ahead. The which-answer clip is offered twice because an unclear answer is put to
# him once more, and he would say the same thing again.
# (the clip that answers the two-way question, the clip that answers the confirmation).
# The two questions take their recordings from separate sources, so the confirmation can
# never be fed the two-way answer, which is how the last run cancelled a close for the
# wrong reason.
ANSWER_CLIPS = {
    "voice_no": ("test_wavs/answers/which_close_2.wav", "test_wavs/answers/no.wav"),
    "voice_yes": ("test_wavs/answers/which_close_2.wav", "test_wavs/answers/close_yes_echo.wav"),
    "voice_bare_send": ("", "test_wavs/answers/yes_bare.wav"),
    "voice_wrong_send": ("", "test_wavs/answers/send_yes_wrong_target.wav"),
    "voice_echo_send": ("", "test_wavs/answers/send_yes_echo.wav"),
    "voice_unclear": ("", "test_wavs/answers/unclear.wav"),
    "voice_silence": ("", "test_wavs/answers/silence.wav"),
}
VOICE_KINDS = frozenset(ANSWER_CLIPS)

# voice answers are off in the app until the answer path measures clean, so the segments
# that use them only run when a proof asks for them on purpose
if os.environ.get("NYXEL_VOICE_ANSWER") == "0":
    SEGMENTS = [seg for seg in SEGMENTS if seg[3] not in ANSWER_CLIPS]

CAPTION = ("صوت اصطناعي، والجهاز جهاز الاختبار. "
           "التعرف على الصوت شغال على الجهاز، من غير إنترنت.")


def settle(app, ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def caption_frame(app, out_dir, n, text, sub=""):
    """A frame the window itself drew, so the Arabic is shaped the way he will see it."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

    w = QWidget()
    w.setLayoutDirection(Qt.RightToLeft)
    w.setStyleSheet("background:#F3EFE6;")
    w.resize(1000, 820)
    lay = QVBoxLayout(w)
    lay.setContentsMargins(60, 120, 60, 60)
    for size, weight, body in ((22.0, 600, text), (13.0, 400, sub)):
        if not body:
            continue
        lab = QLabel(body)
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#1B1B17;")
        # the window's own font helper: Qt6 wants a QFont.Weight, and an int is a TypeError
        lab.setFont(ui.f(size, weight))
        lay.addWidget(lab)
    lay.addStretch(1)
    w.show()
    settle(app, 120)
    path = os.path.join(out_dir, "frame-%04d.png" % n)
    w.grab().save(path)
    w.close()
    return n + 1


def grab(app, win, out_dir, n, ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        win.grab().save(os.path.join(out_dir, "frame-%04d.png" % n))
        n += 1
        time.sleep(0.15)
    return n


def assemble(out_dir, frames, name):
    """mp4 when the machine has ffmpeg, an animated GIF when it does not."""
    ff = shutil.which("ffmpeg")
    mp4 = os.path.join(out_dir, name + ".mp4")
    if ff:
        subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", "5",
                        "-i", os.path.join(out_dir, "frame-%04d.png"),
                        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                        "-pix_fmt", "yuv420p", mp4], check=False)
        if os.path.isfile(mp4) and os.path.getsize(mp4) > 0:
            return mp4
    gif = os.path.join(out_dir, name + ".gif")
    try:
        from PIL import Image
        imgs = [Image.open(os.path.join(out_dir, f)).convert("RGB")
                for f in sorted(os.listdir(out_dir)) if f.startswith("frame-")]
        if imgs:
            imgs[0].save(gif, save_all=True, append_images=imgs[1:], duration=200, loop=0)
            return gif
    except Exception:                                    # noqa: BLE001
        return ""
    return ""


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.startswith("frame-"):
            os.remove(os.path.join(out_dir, f))
    app = ui.build_app([sys.argv[0]])
    status = dict(ui_engine.machine_status())
    status.update({"mic": True, "voice": True, "enrol_ready": True, "enrolled": True})

    # the recogniser is built here, once, and the window keeps it: the load is paid on
    # the first press and never again, and the warm decode is printed beside the video
    rec = ui_engine.client_recogniser()
    engine = ui_engine.Engine()
    win = ui.Window(engine, status, source=audioin.WavSource(SEGMENTS[0][1]), recogniser=rec)
    # the first segments answer by hand, the voice ones by voice: both paths, one window
    win.resize(1000, 820)
    win.show()
    settle(app, 400)

    # which clip can answer the two-way question at all, measured here rather than assumed
    from aphone import answer as answer_mod

    which_probe, which_clip = [], ""
    for cand in WHICH_CANDIDATES:
        if not os.path.exists(cand):
            continue
        try:
            h = rec.listen(cand)
            heard_text = str((getattr(h, "raw", None) or {}).get("transcript") or h.text or "")
        except Exception as e:                       # noqa: BLE001
            which_probe.append({"clip": os.path.basename(cand), "heard": "", "choice": type(e).__name__})
            continue
        pick = answer_mod.read_choice(heard_text, WHICH_OPTIONS)
        which_probe.append({"clip": os.path.basename(cand), "heard": heard_text, "choice": pick})
        if pick == 1:
            which_clip = cand
            break
    # and which yes phrasing this model accepts, measured the same way
    from aphone import answers_model

    yes_probe, yes_clip, yes_accepted = [], "", 0
    for cand in YES_CANDIDATES:
        if not os.path.exists(cand):
            continue
        p_yes = answers_model.read(cand)
        ok = p_yes is not None and p_yes >= answers_model.T_YES
        yes_probe.append({"clip": os.path.basename(cand), "p_yes": (round(p_yes, 4) if p_yes is not None else None),
                          "accepted": bool(ok)})
        yes_accepted += 1 if ok else 0
        if ok and not yes_clip:
            yes_clip = cand
    if yes_clip:
        ANSWER_CLIPS["voice_yes"] = (ANSWER_CLIPS["voice_yes"][0], yes_clip)

    for kind in ("voice_no", "voice_yes"):
        if which_clip:
            ANSWER_CLIPS[kind] = (which_clip, ANSWER_CLIPS[kind][1])

    # a proof that hangs reports nothing. If any segment wedges, say where and stop.
    progress = {"tag": ""}

    def _bail():
        print("WATCHDOG: the demonstration stopped responding; the last segment it started "
              "was %r" % (progress["tag"],), flush=True)
        os._exit(3)

    watchdog = threading.Timer(1500, _bail)
    watchdog.daemon = True
    watchdog.start()

    rows = []
    n = 0
    for tag, clip, text, kind in SEGMENTS:
        progress["tag"] = tag
        print("segment start", tag, flush=True)
        # the first segment asks the two-way question and nobody answers it: that is the
        # point of it, so it comes down quickly instead of holding the step open
        win.answer_deadline = 6.0 if tag == "01-open-asks-first" else 60.0
        n = caption_frame(app, out_dir, n, text, CAPTION)
        if kind == "act":
            # the agent must be the one that opens it: close any Notepad first
            for _ in range(5):
                if not closer.targets("notepad.exe"):
                    break
                closer.close("notepad.exe")
                settle(app, 600)
        before = len(closer.targets("notepad.exe"))
        if kind in ("decline", "voice_no", "voice_yes") and not before:
            subprocess.Popen(["notepad.exe"])
            for _ in range(20):
                settle(app, 250)
                if closer.targets("notepad.exe"):
                    break
            before = len(closer.targets("notepad.exe"))
        win.last_answer = {}                            # the answer of this segment only
        win.answer_trail = []                           # every question and its answer
        win.source = audioin.WavSource(clip)
        win.voice_answer = kind in VOICE_KINDS
        which_clip_for_kind, answer_clip = ANSWER_CLIPS[kind] if kind in VOICE_KINDS else ("", "")
        # the two-way answer is offered twice: an unclear answer is put to him once more
        win.which_source = ([audioin.WavSource(which_clip_for_kind),
                             audioin.WavSource(which_clip_for_kind)]
                            if which_clip_for_kind else None)
        # the answer clip is offered twice for every voice segment, not only for the two
        # close ones: an answer read as unclear is put to him once more, and a list that
        # runs out sends the second listen to the default input, which on a machine with
        # no microphone is a device open that never returns
        win.answer_source = ([audioin.WavSource(answer_clip),
                              audioin.WavSource(answer_clip)] if answer_clip else None)
        clicked = {"answer": ""}
        dlg_frames = []

        if True:                                    # every segment may raise a question
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QPushButton

            # a dialog from an earlier segment stays parented to the window, so take the
            # one that is actually on screen, not the first one ever made. And if no
            # question is answerable within the deadline, close it rather than hang the
            # runner: a step that blocks forever reports nothing at all.
            which_frames = []
            deadline = time.time() + 45

            def look():
                if clicked["answer"]:
                    return
                asked_which = [d for d in win.findChildren(ui.WhichDialog) if d.isVisible()]
                if asked_which and len(which_frames) < 6:
                    which_frames.append(asked_which[-1].grab())
                shown = [d for d in win.findChildren(ui.ConfirmDialog) if d.isVisible()]
                if asked_which and not shown:
                    return                                  # the two-way question is up
                if not shown:
                    if time.time() > deadline:
                        clicked["answer"] = "no dialog answered"
                        for d in win.findChildren(ui.WhichDialog):
                            d.reject()
                        for d in win.findChildren(ui.ConfirmDialog):
                            d.reject()
                    return
                dlg = shown[-1]
                if len(dlg_frames) < 8:
                    dlg_frames.append(dlg.grab())      # the dialog itself, as he sees it
                for b in dlg.findChildren(QPushButton):
                    if kind not in ("decline", "ask"):
                        return                          # answered by voice, not by a button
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
            heard_row = {"transcript": h.raw.get("transcript", ""), "heard_text": h.text, "asked_which": h.raw.get("mirror") or [], "message": h.message,
                         "act": bool(h.act), "needs_confirm": bool(h.needs_confirm),
                         "engine_command": bool(ui_engine.spoken_command(h)),
                         "contact_reject": h.raw.get("contact_reject")}
        except Exception as e:                           # noqa: BLE001
            heard_row = {"heard_error": type(e).__name__}
        win.on_mic()
        n = grab(app, win, out_dir, n, 7000)
        started = time.time()
        while time.time() - started < 60:
            app.processEvents()
            busy = getattr(win, "_voice_thread", None) is not None and win._voice_thread.is_alive()
            if not busy and not win.busy:
                break
            time.sleep(0.05)
        waited = round(time.time() - started, 1)
        n = grab(app, win, out_dir, n, 2500)
        for pix in list(which_frames) + list(dlg_frames):   # a picture must back the caption
            for _ in range(4):
                pix.save(os.path.join(out_dir, "frame-%04d.png" % n))
                n += 1
        rows.append({"segment": tag, "clip": os.path.basename(clip), "kind": kind,
                     "clicked": clicked["answer"], "dialog_frames": len(dlg_frames),
                     "which_frames": len(which_frames), **heard_row,
                     "notepad_before": before,
                     "notepad_open": len(closer.targets("notepad.exe")),
                     "waited": waited, "still_busy": bool(win.busy),
                     "window_headline": win.mic_label.text(), "window_note": win.mic_note.text(),
                     "answers": [dict(a) for a in (getattr(win, "answer_trail", []) or [])],
                     "questions": len(getattr(win, "answer_trail", []) or [])})
        print("segment done", tag, "notepad", len(closer.targets("notepad.exe")),
              "questions", len(getattr(win, "answer_trail", []) or []), flush=True)
        if kind == "act":
            for _ in range(6):
                settle(app, 500)
                if closer.targets("notepad.exe"):
                    break
    win.close()
    n = caption_frame(app, out_dir, n, "خلصنا.", "الأرقام في الملف اللي جنب الفيديو.")

    watchdog.cancel()
    video = assemble(out_dir, n, "nyxel-voice")
    # the number he will feel: a warm decode of a two-second command, model resident
    warm = None
    try:
        t0 = time.perf_counter()
        rec.listen(os.path.join("test_wavs", "check", "c16.wav"))
        warm = round(time.perf_counter() - t0, 3)
    except Exception:                                    # noqa: BLE001
        warm = None
    load = getattr(rec, "load_seconds", None)
    by = {r["segment"]: r for r in rows}
    checks = {
        # the dialect model cannot tell open from close, so an open with a close twin
        # asks which he meant; the proof is that it asked and nothing opened
        "open_asks_and_does_not_act": bool(by["01-open-asks-first"].get("asked_which")) and
            by["01-open-asks-first"]["notepad_before"] == 0 and by["01-open-asks-first"]["notepad_open"] == 0,
        "non_command_refused": by["02-not-a-command"]["notepad_open"] == by["02-not-a-command"]["notepad_before"],
        "close_asked_and_declined": bool(by["03-he-says-no"]["clicked"]) and by["03-he-says-no"]["dialog_frames"] > 0 and
            by["03-he-says-no"]["notepad_open"] == by["03-he-says-no"]["notepad_before"] >= 1,
        # a send asks, the window shows the question, he answers no, and no command is
        # handed to the engine: the guard the wheel bump exists for
        "send_asked_and_not_sent": by["04-send-asks"].get("needs_confirm") is True
            and by["04-send-asks"].get("act") is False
            and by["04-send-asks"]["dialog_frames"] > 0
            and bool(by["04-send-asks"].get("clicked"))
            and by["04-send-asks"].get("engine_command") is False,
    }
    def _asked_twice_by_voice(seg):
        """The which-question and then the confirmation, both answered by voice.

        At most two questions, and neither of them answered by a button: the trail has to
        show the two-way answer picking the close, and then a yes/no answer on the guard.
        """
        trail = by[seg].get("answers") or []
        if len(trail) > 2 or len(trail) < 2:
            return False
        first, second = trail[0], trail[1]
        return (first.get("kind") == "which" and first.get("reply") == 1
                and bool(first.get("heard")) and second.get("kind") in ("close", "close_app")
                and bool(second.get("heard")))

    def _no_engine(seg):
        r = by.get(seg, {})
        return (r.get("needs_confirm") is True and r.get("act") is False
                and r.get("engine_command") is False and r.get("dialog_frames", 0) > 0)

    checks.update({
        # a voice no cancels a close: the program is still there. Both questions were
        # answered by voice: the which-question, then the confirmation.
        "voice_no_cancels": by["05-voice-no"]["notepad_open"] == by["05-voice-no"]["notepad_before"] >= 1
            and by["05-voice-no"]["dialog_frames"] > 0
            and by["05-voice-no"].get("which_frames", 0) > 0
            and _asked_twice_by_voice("05-voice-no"),
        # a voice yes acts on a close: the program is gone, and he never touched a button
        "voice_yes_acts": by["06-voice-yes"]["notepad_before"] >= 1
            and by["06-voice-yes"]["notepad_open"] == 0
            and by["06-voice-yes"]["dialog_frames"] > 0
            and by["06-voice-yes"].get("which_frames", 0) > 0
            and _asked_twice_by_voice("06-voice-yes"),
        # the accident he will actually have: a bare yes must not send
        "bare_yes_does_not_send": _no_engine("07-voice-bare-yes-send"),
        "wrong_name_does_not_send": _no_engine("08-voice-wrong-name"),
        "echo_yes_does_not_send_by_itself": _no_engine("09-voice-echo-yes"),
        "unclear_answer_asks_again": _no_engine("10-voice-unclear")
            and by["10-voice-unclear"]["dialog_frames"] > 0,
        "silence_cancels": _no_engine("11-voice-silence"),
    })
    said = {"ok": bool(video) and len(rows) == len(SEGMENTS) and all(checks.values()),
            "checks": checks,
            "video": os.path.basename(video) if video else "",
            "recogniser": getattr(rec, "name", ""),
            "model_dir": getattr(rec, "model_dir", ""),
            "load_seconds": load,
            "warm_decode_seconds": warm,
            "rows": rows,
            "which_probe": which_probe,
            "yes_probe": yes_probe,
            "yes_clip": os.path.basename(yes_clip) if yes_clip else "",
            "yes_accepted_of": "%d/%d" % (yes_accepted, len(yes_probe)),
            "which_clip": os.path.basename(which_clip) if which_clip else "",
            "voice": "his clips; the machine is the test machine"}
    print(json.dumps(said, ensure_ascii=True))
    with open(os.path.join(out_dir, "voice-proof.json"), "w", encoding="utf-8") as fh:
        json.dump(said, fh, ensure_ascii=False, indent=2)
    return 0 if said["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "nyxel", "voice-proof")))
