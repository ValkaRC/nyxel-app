"""The window's side of the engine.

One job: take a sentence, turn it into steps, and report each step as it happens.
It calls the same modules the console commands call - plan, apps, Agent,
SafetyPolicy - and adds nothing to how the agent thinks.

Two promises it keeps to the window:

  a step is only ticked when something was read back (a window title, the file
  on disk, the engine's own witness), and

  a step that fails carries the reason it failed, in words, and stays.

The microphone is not wired here. What the window may claim about it comes from
`machine_status`, which asks the microphone and the recogniser themselves.
"""
from __future__ import annotations

import os
import time
from datetime import datetime

from . import apps as apps_mod
from . import paths
from . import plan as plan_mod
from .hardware import model_dir, resolve_model
from .paths import app_root
from .safety import MODE_CONFIRM, SafetyPolicy

ROOT = app_root()
MODEL_DIR = model_dir(ROOT)

# ------------------------------------------------------------ the speech layer
# The enrolment flow lives in the speech layer's package. The window owns only
# two things it must not guess: which base checkpoint to learn from, and where
# the recordings and the finished model land. Everything else is its business.
VOICE_PKG = "ar_eg_voice"


def voice_dir() -> str:
    """The folder the window owns for voice: recordings, the model, the pointer."""
    override = os.environ.get("NYXEL_VOICE_DIR")
    if override:
        return override
    base = os.environ.get("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "Nyxel", "voice")


BASE_CKPT = "win_base.pt"          # the shipped base checkpoint
BASE_VOCAB = "vocab.json"          # its vocabulary, beside it, exactly this name


def base_checkpoint(root: str = "") -> str:
    """The shipped base checkpoint, by name. Its vocabulary sits beside it."""
    override = os.environ.get("NYXEL_VOICE_CKPT")
    if override:
        return override if os.path.isfile(override) else ""
    path = os.path.join(root or ROOT, "models", BASE_CKPT)
    if os.path.isfile(path):
        return path
    # a machine that got the voice as a wheel has no models folder of ours: the
    # package carries its own checkpoint, and asking it is not guessing a path
    try:
        from ar_eg_voice import paths as voice_paths
        shipped = voice_paths.model_path()
    except Exception:                                   # noqa: BLE001
        return ""
    return shipped if os.path.isfile(shipped) else ""


def voice_trouble() -> str:
    """Why the four calls cannot be built, as a short code, or "" when nothing is missing.

    The window has to say which of the voice's states this machine is in, and a
    sentence chosen by matching words in an error message would drift the moment
    the message changed. The code is decided here, once, and both the log line and
    the sentence are built from it.
    """
    try:
        from ar_eg_voice.enrolment import Enrolment  # noqa: F401
    except Exception:                                   # noqa: BLE001
        return "no_package"
    if not base_checkpoint():
        return "no_model"
    # the speech layer opens vocab.json beside the checkpoint by that exact name;
    # without it finish() dies, so it counts as a missing model file here
    if not os.path.isfile(os.path.join(os.path.dirname(base_checkpoint()), BASE_VOCAB)):
        return "no_model"
    return ""


def voice_enrolment():
    """The client for the four calls, or (None, why) when it cannot be built."""
    code = voice_trouble()
    if code == "no_package":
        try:
            from ar_eg_voice.enrolment import Enrolment  # noqa: F401
            detail = ""
        except Exception as exc:                        # noqa: BLE001
            detail = type(exc).__name__
        return None, f"طبقة الصوت مش متسطّبة ({detail})"
    if code == "no_model":
        ckpt = base_checkpoint()
        if not ckpt:
            return None, f"موديل الصوت الأساسي مش موجود ({BASE_CKPT})"
        return None, f"موديل الصوت ناقص: {BASE_VOCAB} مش موجود جنب {BASE_CKPT}"
    try:
        from ar_eg_voice.enrolment import Enrolment
        return Enrolment(base_ckpt=base_checkpoint(), workdir=voice_dir()), ""
    except Exception as exc:                            # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def voice_model():
    """What the speech layer says about the finished model: a dict, or None.

    It is strict on purpose - a pointer file that parses, a model that exists and
    is over 1 MB, and twenty clips used - so a half-finished session cannot make
    the microphone claim it can hear him.
    """
    try:
        from ar_eg_voice.enrolment import active_model
        return active_model(voice_dir())
    except Exception:                                   # noqa: BLE001
        return None


def machine_status() -> dict:
    """What this machine can actually do right now, asked rather than assumed."""
    st = {"model": False, "model_file": "", "model_error": "",
          "mic": False, "mic_why": "", "voice": False, "voice_why": "",
          "enrolled": False, "root": ROOT}
    try:
        path, _tier = resolve_model(ROOT)
        st["model_file"] = os.path.basename(path)
        st["model"] = os.path.exists(path)
        if not st["model"]:
            st["model_error"] = f"مفيش ملف موديل في {MODEL_DIR}"
    except Exception as exc:
        st["model_error"] = f"{type(exc).__name__}: {exc}"
    try:
        from . import mic
        ok, why = mic.device_available()
        st["mic"] = bool(ok)
        st["mic_why"] = str(why)
    except Exception as exc:
        st["mic_why"] = f"{type(exc).__name__}: {exc}"
    # what the microphone uses now is the speech client, not the old vosk path: the
    # question "can this machine hear him" is answered by whether the client builds
    got, why = voice_enrolment()
    st["enrol_ready"] = got is not None
    st["enrol_why"] = why
    # three states, each with its own words: no package, package but no model, built
    st["enrol_code"] = "" if got is not None else (voice_trouble() or "not_built")
    st["voice"] = bool(got is not None)
    st["voice_why"] = "" if got is not None else why
    # the old recogniser is still reported, because the doctor command speaks about it,
    # but it no longer decides whether the microphone button works
    try:
        from .voice import voice_status
        old = voice_status(os.path.join(ROOT, "models"))
        st["vosk"] = bool(old.get("stt_available"))
        st["vosk_why"] = str(old.get("stt_error") or "")
    except Exception as exc:                            # noqa: BLE001
        st["vosk"] = False
        st["vosk_why"] = f"{type(exc).__name__}: {exc}"
    st["voice_dir"] = voice_dir()
    st["enrolled"] = (voice_model() is not None) if st["enrol_ready"] else False
    return st


VOICE_NO_PACKAGE = "no_package"
VOICE_NO_MODEL = "no_model"
VOICE_NOT_BUILT = "not_built"
VOICE_READY = "ready"
VOICE_UNKNOWN = "unknown"

_VOICE_SENTENCE = {
    VOICE_NO_PACKAGE: "برنامج الصوت مش متسطّب على الجهاز ده. اكتب أمرك تحت.",
    VOICE_NO_MODEL: "برنامج الصوت متسطّب، بس موديل الصوت مش موجود. اكتب أمرك تحت.",
    VOICE_NOT_BUILT: "برنامج الصوت وموديله موجودين، بس مقدرتش أشغّله. اكتب أمرك تحت.",
}


def voice_state(status: dict) -> str:
    """Which of the voice's states this machine is in, from what it reported."""
    st = status or {}
    if st.get("enrol_ready"):
        return VOICE_READY
    code = str(st.get("enrol_code") or "")
    if code == "no_package":
        return VOICE_NO_PACKAGE
    if code == "no_model":
        return VOICE_NO_MODEL
    if code == "not_built":
        return VOICE_NOT_BUILT
    return VOICE_UNKNOWN


def voice_sentence(status: dict) -> str:
    """The sentence for a voice that cannot be used, or "" when the voice is fine.

    A person reading the window should be able to tell which state the machine is
    in from the words alone, without a log.
    """
    return _VOICE_SENTENCE.get(voice_state(status), "")


MIC_WORKING = "working"
MIC_NEEDS_VOICE = "needs_voice"
MIC_UNAVAILABLE = "unavailable"


def mic_state(status: dict) -> str:
    """What the microphone button may claim, from what the machine reported.

    Two states. "working" needs a microphone and a recogniser, both read from the machine,
    and nothing else. Enrolment was never a condition for the recogniser: with no enrolled
    model it runs the shipped checkpoint, and with the general folder installed it runs
    that. Requiring a recording was a gate in the window, not a limit of the machine, and it
    made the program unusable for someone who does not want to record forty sentences.

    MIC_NEEDS_VOICE stays named so an older caller does not break on the name, but nothing
    returns it any more, and the tests say so.
    """
    st = status or {}
    if not st.get("mic") or not st.get("voice"):
        return MIC_UNAVAILABLE
    return MIC_WORKING


def client_recogniser():
    """The recogniser this machine has, behind the interface the window knows.

    Which engine answered is not the window's business: it gets words, a confidence and
    whether it may act. Swapping in a general recogniser is a different class here and
    nothing else.
    """
    from .recogniser import for_this_machine

    return for_this_machine(base_checkpoint(), voice_dir())


def unsure_headline(heard) -> str:
    """The headline when nothing is run. A question (which of two directions did he mean)
    is not a failure to understand him, so it must not say that he was not understood."""
    raw = getattr(heard, "raw", None) or {}
    if raw.get("mirror"):
        return "سمعتك، بس مش متأكد"
    return "معلش، مفهمتش"


# What a transcript has to be before it is allowed to become anything: a question, an
# action, or a line on screen. «هه», «III», and a whisper produced by a microphone that is
# delivering nothing are all the same thing - not words - and asking «أعمله؟» about them is
# what made him lose an hour to a dialog that could never be answered.
QUIET_FLOOR_DBFS = -45.0
MIN_ARABIC_LETTERS = 3


def _arabic_letters(text: str) -> int:
    return sum(1 for ch in str(text or "") if "\u0620" <= ch <= "\u06ff")


def junk_reason(text: str, level_dbfs: float | None = None) -> str:
    """Why this is not something he said, in one plain line, or "" when it is.

    The rules are the ones he named: nothing Latin, at least three Arabic letters, no
    letter repeated to fill the whole phrase, and nothing at all from a sentence that
    arrived under -45 dBFS.
    """
    said = str(text or "").strip()
    if not said:
        return "مسمعتش حاجة، قرّب من المايك أو اختار جهاز تاني"
    letters = [ch for ch in said if "\u0620" <= ch <= "\u06ff"]
    if not letters:
        return "مسمعتش حاجة، قرّب من المايك أو اختار جهاز تاني"
    if len(letters) < MIN_ARABIC_LETTERS:
        return "مسمعتش حاجة، قرّب من المايك أو اختار جهاز تاني"
    # «هههههه» is one letter repeated: a breath, not a sentence
    if len(set(letters)) == 1:
        return "مسمعتش حاجة، قرّب من المايك أو اختار جهاز تاني"
    if level_dbfs is not None and float(level_dbfs) < QUIET_FLOOR_DBFS:
        return "الصوت واصل واطي جدًا، قرّب من المايك أو اختار جهاز تاني"
    return ""


class _DeliveringSource:
    """Records from the first input that delivers sound, so a dead default is not fatal."""

    def __init__(self, live_mod, seconds: float = 3.0):
        self.live = live_mod
        self.seconds = seconds

    def record(self, seconds: float | None = None) -> str:
        return self.live.record_any(float(seconds or self.seconds))


def listen_once(status: dict | None = None, source=None, recogniser=None,
                runner=None, phrases=None) -> dict:
    """One press of the microphone: record, recognise, and report the verdict.

    The audio source is swappable on purpose: the shipped path records the default
    input, and the tests hand it a wav. Nothing here decides what to do about the
    verdict - that is the engine's job, and its gates still apply.
    """
    st = status if status is not None else machine_status()
    state = mic_state(st)
    if state != MIC_WORKING:
        return {"ok": False, "state": state, "wav": "", "verdict": None,
                "why": voice_sentence(st) or "الصوت مش جاهز دلوقتي"}
    if source is None:
        # a device that hands back zeros is not a man who said nothing: record from the
        # first input that delivers sound, and only fall back to the plain recorder
        from . import live as live_mod
        source = _DeliveringSource(live_mod)
    try:
        wav = source.record()
        # the same lift the live path applies: a distant microphone must not be the reason
        # the words are missed, and a loud one is left exactly as it was
        try:
            from .live import normalise_file
            wav = normalise_file(wav)
        except Exception:                                # noqa: BLE001
            pass
    except Exception as exc:                            # noqa: BLE001
        return {"ok": False, "state": state, "wav": "", "verdict": None,
                "why": f"مقدرتش أسجّل: {type(exc).__name__}: {exc}"}
    # a recording that is exactly zeros is not a whisper: on Windows a blocked microphone
    # opens, records, and hands back nothing, and calling that "مفهمتش" blames his speech
    try:
        from .live import file_is_dead
        if file_is_dead(wav):
            # the listen happened and the file is real: it holds silence. That is not a
            # failed listen - treating it as one made the guard keep the question open and
            # ask again, which is the retry storm that hung the voice proof for 21 minutes.
            # It is silence, said plainly, with the microphone named as the reason.
            return {"ok": True, "state": state, "wav": wav, "verdict": None,
                    "heard": None, "dead": True,
                    "why": ("المايك سجّل سكوت كامل. ويندوز ممكن يكون مانع البرنامج: "
                            "الإعدادات > الخصوصية > الميكروفون.")}
    except Exception:                                    # noqa: BLE001
        pass
    try:
        if recogniser is None and runner is not None:
            # an old caller handing a bare client: wrap it, do not know its type
            class _Wrapped:
                def listen(self, path):
                    from .recogniser import Heard
                    v = runner.listen(path, phrases or []) or {}
                    return Heard(text=str(v.get("heard") or ""), act=bool(v.get("act")),
                                 needs_confirm=bool(v.get("needs_confirm")),
                                 message=str(v.get("message") or ""),
                                 confirm=str(v.get("confirm") or ""), raw=dict(v))
            recogniser = _Wrapped()
        rec = recogniser or client_recogniser()
        heard = rec.listen(wav)
    except Exception as exc:                            # noqa: BLE001
        return {"ok": False, "state": state, "wav": wav, "verdict": None, "heard": None,
                "why": f"مقدرتش أسمع: {type(exc).__name__}: {exc}"}
    return {"ok": True, "state": state, "wav": wav, "verdict": getattr(heard, "raw", None),
            "heard": heard, "why": ""}


# ------------------------------------------------------------ the live microphone
# Two decoders, and the cheap one goes first. The closed-vocabulary client that ships in the
# build answers in about twenty milliseconds; the general model takes seconds. So an order it
# can resolve never waits for the big one, and the big one is asked only when the fast one
# cannot decide. The numbers are measured in `nyxel live-proof`, not assumed here.
_FAST = {"client": None, "key": ""}
_GENERAL = {"client": None, "key": ""}


def _phrase_list() -> list:
    try:
        from ar_eg_voice.enrolment import HELD_OUT, PROMPTS
        return list(PROMPTS) + list(HELD_OUT)
    except Exception:                                    # noqa: BLE001
        return []


def fast_recogniser():
    """The closed-vocabulary decoder, built once and kept."""
    from .recogniser import CommandClient

    key = base_checkpoint() + "|" + voice_dir()
    if _FAST["client"] is None or _FAST["key"] != key:
        _FAST["client"] = CommandClient(base_checkpoint(), voice_dir(), _phrase_list())
        _FAST["key"] = key
    return _FAST["client"]


def general_recogniser():
    """The general Arabic model, or None when this machine does not have it."""
    from .recogniser import WhisperRecogniser, asr_dir

    where = asr_dir()
    if not where:
        return None
    if _GENERAL["client"] is None or _GENERAL["key"] != where:
        _GENERAL["client"] = WhisperRecogniser(where, _phrase_list())
        _GENERAL["key"] = where
    return _GENERAL["client"]


def listening_line() -> str:
    """One Arabic line saying which checkpoint will hear him, so nobody has to guess.

    It asks where the model is, not whether it loads: building the general model at window
    open would cost half a second and a few hundred megabytes for a machine that may never
    press the microphone.
    """
    from .recogniser import asr_dir

    try:
        where = asr_dir()
    except Exception:                                    # noqa: BLE001
        where = ""
    if where:
        return "بيسمع بالموديل الكبير اللي في models: أول محاولة."
    return "بيسمع بالموديل الصغير اللي جوه: أوامر مباشرة بس، وبيرد على طول."


def _usable(heard) -> bool:
    """Whether this decode is worth acting on: it named something and it is not a guess."""
    if heard is None:
        return False
    return bool(getattr(heard, "act", False) or getattr(heard, "needs_confirm", False))


def hear_utterance(wav: str, status: dict | None = None, recogniser=None) -> dict:
    """Hear one finished sentence: the fast decoder first, the general one only if needed.

    Returns what `listen_once` returns, plus `engine` and the seconds each decoder took, so
    the window and the proof quote measurements instead of describing speed.
    """
    import time as _time

    st = status if status is not None else machine_status()
    state = mic_state(st)
    if state != MIC_WORKING:
        return {"ok": False, "state": state, "wav": wav, "verdict": None,
                "why": voice_sentence(st) or "الصوت مش جاهز دلوقتي", "engine": ""}
    timings = {}
    heard = None
    engine = ""
    t0 = _time.perf_counter()
    try:
        heard = fast_recogniser().listen(wav)
        engine = "fast"
    except Exception as exc:                             # noqa: BLE001
        heard = None
        timings["fast_error"] = f"{type(exc).__name__}: {exc}"
    timings["fast"] = round(_time.perf_counter() - t0, 3)

    if not _usable(heard):
        general = recogniser if recogniser is not None else None
        if general is None:
            try:
                general = general_recogniser()
            except Exception:                            # noqa: BLE001
                general = None
        # only ask the big one when it is a different engine: asking it to repeat the fast
        # decoder's own answer would cost seconds for nothing
        if general is not None and getattr(general, "name", "") != getattr(
                fast_recogniser(), "name", ""):
            t1 = _time.perf_counter()
            try:
                heard = general.listen(wav)
                engine = "general"
            except Exception as exc:                     # noqa: BLE001
                timings["general_error"] = f"{type(exc).__name__}: {exc}"
            timings["general"] = round(_time.perf_counter() - t1, 3)

    # something was heard but it is not an order: do not ask him to say it again, offer
    # what it heard and let a yes decide. The wrong action stays impossible because nothing
    # runs without that yes.
    offer = ""
    if not _usable(heard):
        offer = str(getattr(heard, "text", "") or "").strip()
    return {"ok": heard is not None, "state": state, "wav": wav,
            "verdict": getattr(heard, "raw", None), "heard": heard, "why": "",
            "engine": engine, "seconds": timings, "offer": offer}


# The kinds nothing downstream can confirm: the engine has no action for a send or a
# call, so it never reaches its own policy and never asks. A confirmation for one of
# these is the window's to raise, and until it is answered nothing is handed over.
WINDOW_ASKS = frozenset({"send_message", "call"})


def kind_of(heard) -> str:
    """Which action was heard, or "" when the interface did not say."""
    if heard is None:
        return ""
    if isinstance(heard, dict):
        return str(heard.get("kind") or "")
    action = getattr(heard, "action", None)
    if isinstance(action, dict):
        return str(action.get("kind") or "")
    if isinstance(action, (tuple, list)) and action:
        return str(action[0] or "")
    raw = getattr(heard, "raw", None) or {}
    return str(raw.get("kind") or "")


def asks_in_window(heard) -> bool:
    """A confirmation that has to be raised here: it is needed and the engine will not."""
    if heard is None:
        return False
    flag = heard.get("needs_confirm") if isinstance(heard, dict) else getattr(heard, "needs_confirm", False)
    return bool(flag) and kind_of(heard) in WINDOW_ASKS


def window_must_ask(heard) -> bool:
    """Does the window have to raise the ask, whatever the decoder said?

    A decoder that calls a send an ordinary action - the closed-vocabulary one does, its
    `act` is true for «ابعت رساله لساره» - would otherwise reach the engine with nothing
    asking first. The engine's own gate is not the guard we promised: the ask lives in the
    window, in every mode. So a send or a call asks here, and only then does anything run.
    """
    if heard is None:
        return False
    if asks_in_window(heard):
        return True
    usable = bool(getattr(heard, "act", False) or getattr(heard, "needs_confirm", False))
    return usable and kind_of(heard) in WINDOW_ASKS


def spoken_command(heard) -> str:
    """What to run from what was heard, or nothing when it may not be run.

    A guard that reports needs_confirm and hands the command to the engine anyway is not
    a guard, so an ask whose confirmation only the window can raise yields nothing to
    run: the answer comes first, the sentence second.
    """
    if heard is None:
        return ""
    if isinstance(heard, dict):
        if heard.get("needs_confirm") or heard.get("act"):
            if asks_in_window(heard):
                return ""
            return str(heard.get("heard") or heard.get("text") or "")
        return ""
    if not getattr(heard, "usable", False):
        return ""
    if asks_in_window(heard):
        return ""
    return heard.text


def _window_title() -> str:
    """The title of the window in front, when this machine can be asked."""
    try:
        from .backends.windows import PywinautoDriver
        return PywinautoDriver().window_title() or ""
    except Exception:
        return ""


def _action_caption(action) -> str:
    """One Arabic line for what the agent just did."""
    label = getattr(action, "label", "") or ""
    name = getattr(action, "name", "")
    if name == "tap":
        return f"دوست على «{label}»" if label else "دوست على عنصر في الشاشة"
    if name == "type":
        text = getattr(action, "text", "") or ""
        return f"كتبت «{text}»" if text else "كتبت في الخانة"
    if name == "scroll":
        return "نزلت في الصفحة"
    if name == "back":
        return "رجعت خطوة لورا"
    if name == "done":
        return "خلصت الخطوات"
    return f"عملت {name or 'خطوة'}"


# --------------------------------------------------------------- the rule
# What the engine may do without being asked. Opening is what a person means when
# they say it; closing takes something away from them, and a write changes what is
# on disk. The decoder is constrained to forty phrases, so fluent speech that is
# not a command still wins something ("الجو حر النهارده" came back as close
# Notepad at margin 8.18), and a margin cannot be the judge of that. The intent is.
GATE_ACT = "act"
GATE_ASK = "ask"

_ACTS_ALONE = ("open", "find", "system")
# Which intents are the destructive kind, and the wheel's own classification decides
# what "destructive" means: the layer maps its intent onto the wheel's kind and asks
# recogniser.destructive_kinds(). Two hand-written lists that were meant to agree is
# exactly how lock asked here and acted in the engine this layer imports.
_INTENT_KIND = {"close": "close_app", "quit": "close_app", "dismiss": "close_app",
                "kill": "end_process"}


def _asks_first(intent: str) -> bool:
    from .recogniser import destructive_kinds

    kind = _INTENT_KIND.get((intent or "").lower())
    return bool(kind) and kind in destructive_kinds()


_ASKS_FIRST = frozenset(_INTENT_KIND)


def action_gate(command) -> tuple[str, str]:
    """Whether this command may act on its own, and the reason it must be asked about."""
    intent = (getattr(command, "intent", "") or "").strip().lower()
    writes = getattr(command, "writes", "") or ""
    if writes:
        return GATE_ASK, f"كتابة ملف: {writes}"
    if _asks_first(intent):
        return GATE_ASK, f"قفل برنامج: {getattr(command, 'program', '')}"
    if intent in _ACTS_ALONE:
        return GATE_ACT, ""
    return GATE_ASK, f"أمر مش معروف: {intent or 'من غير نية'}"


def system_gate(intent: str) -> tuple[str, str]:
    """Which of the machine's own actions may run without being asked.

    Locking is the one that cannot be undone with a click, and a decoder that is
    constrained to forty phrases will still find "اقفل الشاشه" in a sentence about
    the weather (it did, on the base model, at margin 4.25). So it asks.
    """
    from . import systemops

    if intent == systemops.LOCK:
        return GATE_ASK, "قفل الجهاز"
    if intent in (systemops.SCREENSHOT, systemops.VOLUME_UP, systemops.VOLUME_DOWN):
        return GATE_ACT, ""
    return GATE_ASK, f"أمر نظام مش معروف: {intent}"


class Engine:
    """Run one sentence, report every step. Blocking; the window calls it off-thread."""

    def __init__(self, confirm=None):
        self.confirm = confirm
        self.out_dir = ""

    # ------------------------------------------------------------------ run
    def run(self, task: str, emit) -> dict:
        task = (task or "").strip()
        if not task:
            emit({"kind": "say", "text": "مفيش أمر."})
            return {"ok": False, "reason": "مفيش أمر"}
        self.out_dir = os.path.join(
            paths.log_dir(ROOT), "ui-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        os.makedirs(self.out_dir, exist_ok=True)

        try:
            preview = plan_mod.make(task)
        except Exception as exc:
            emit({"kind": "step_failed", "n": 1, "caption": "مقدرتش أفهم الأمر",
                  "reason": f"{type(exc).__name__}: {exc}"})
            return {"ok": False}

        steps = list(getattr(preview, "steps", []) or [])
        emit({"kind": "plan", "steps": [
            {"n": s.number, "text": s.text, "kind": s.kind} for s in steps]})

        results = []
        for step in steps:
            try:
                res = apps_mod.resolve(step.text)
            except Exception as exc:
                emit({"kind": "step_failed", "n": step.number, "caption": step.text,
                      "reason": f"{type(exc).__name__}: {exc}"})
                results.append({"ok": False})
                continue
            if res.kind == "refuse":
                # it is not a step to try on the screen: the answer is no, and the
                # reason is the whole message
                emit({"kind": "step_failed", "n": step.number, "caption": step.text,
                      "reason": res.why or "مش هعملها"})
                results.append({"ok": False})
                continue
            if res.kind == "system":
                # the machine's own four actions need no window and no model
                results.append(self._system(step, res, emit))
                continue
            if not res.by_command:
                # the screen path takes the whole sentence, like the console does
                return self._screen(task, emit, start_n=step.number)
            results.append(self._direct(step, res, emit))
        ok = all(r.get("ok") for r in results) if results else False
        emit({"kind": "done", "ok": ok})
        return {"ok": ok, "out_dir": self.out_dir}

    # -------------------------------------------------------------- system
    def _system(self, step, res, emit) -> dict:
        from . import systemops

        n = step.number
        intent = res.system
        names = {systemops.SCREENSHOT: "لقطة شاشة", systemops.LOCK: "قفل الجهاز",
                 systemops.VOLUME_UP: "تعلية الصوت", systemops.VOLUME_DOWN: "توطية الصوت"}
        name = names.get(intent, intent)
        emit({"kind": "step", "n": n, "caption": f"هعمل {name}"})
        gate, why_ask = system_gate(intent)
        if gate == GATE_ASK:
            if self.confirm is None or not self.confirm("system", f"هعمل {name}", "system"):
                emit({"kind": "step_failed", "n": n,
                      "caption": f"ملغى: {why_ask} محتاج موافقة",
                      "reason": "مفيش موافقة، فمعملتهاش." if self.confirm is not None
                      else f"{why_ask} محتاج موافقة، ومفيش حد يسأله هنا."})
                return {"ok": False}
        out = systemops.run(intent, root=ROOT)
        if not out.get("ok"):
            emit({"kind": "step_failed", "n": n, "caption": f"مقدرتش أعمل {name}",
                  "reason": out.get("why") or out.get("reason") or "ماشتغلتش"})
            return {"ok": False}
        where = out.get("path") or ""
        evidence = [f"action: {intent}"] + ([f"file: {where}"] if where else [])
        emit({"kind": "step_done", "n": n, "ok": True, "caption": f"عملت {name}",
              "evidence": evidence, "verified": bool(out.get("ok")),
              "verified_note": (f"اتأكدت: الصورة اتحفظت في {where}" if where else "اتعملت")})
        return {"ok": True}

    # -------------------------------------------------------------- direct
    def _direct(self, step, res, emit) -> dict:
        cmd = res.command
        app = res.app
        name = app.name_ar if app is not None else cmd.program
        n = step.number
        caption = "هكتب الملف اللي في الأمر" if cmd.writes else f"هفتح {name}"
        if not cmd.writes and _asks_first(cmd.intent):
            caption = f"هقفل {name}"
        emit({"kind": "step", "n": n, "caption": caption})

        if cmd.writes:
            return self._write(step, cmd, emit)
        gate, why_ask = action_gate(cmd)
        if gate == GATE_ASK:
            # nobody to ask is not a yes: the close does not happen
            if self.confirm is None or not self.confirm("close", f"هقفل {name}", "close"):
                emit({"kind": "step_failed", "n": n,
                      "caption": f"ملغى: {why_ask}",
                      "reason": "مفيش موافقة، فمقفلتش حاجة." if self.confirm is not None
                      else "الحاجة دي محتاجة موافقة، ومفيش حد يسأله هنا."})
                return {"ok": False}
        closing = _asks_first(cmd.intent)
        out = apps_mod.run(cmd)
        if not out.get("ok"):
            emit({"kind": "step_failed", "n": n,
                  "caption": f"مقدرتش أقفل {name}" if closing else f"مقدرتش أفتح {name}",
                  "reason": out.get("reason") or "الأمر ماشتغلش"})
            return {"ok": False}

        if closing:
            # a close is proved by the process being gone, never by a window title: the
            # window it was in is the thing that just disappeared. Saying "فتحت المفكرة"
            # after a close is the kind of green that is not green.
            from . import closer

            still = closer.targets(cmd.program)
            closed = int(out.get("closed") or 0)
            ok = not still
            emit({"kind": "step_done" if ok else "step_failed", "n": n, "ok": ok,
                  "caption": f"قفلت {name}" if ok else f"لسه شغال: {name}",
                  "reason": "" if ok else "البرنامج لسه مفتوح",
                  "evidence": [f"program: {cmd.program}", f"closed: {closed}",
                               f"still open: {len(still)}"],
                  "verified": ok,
                  "verified_note": ("اتأكدت: مفيش عملية بالاسم ده شغالة"
                                    if ok else "لسه فيه عملية شغالة")})
            return {"ok": ok}

        title = ""
        want = tuple(getattr(app, "detect", ()) or ())
        for _ in range(6):
            time.sleep(0.5)
            title = _window_title()
            if title and any(h.lower() in title.lower() for h in want):
                break
        verified = bool(title) and any(h.lower() in title.lower() for h in want)
        evidence = [f"program: {cmd.program}", f"pid: {out.get('launched')}"]
        if title:
            evidence.append(f"foreground: {title}")
        emit({"kind": "step_done", "n": n, "ok": True, "caption": f"فتحت {name}",
              "evidence": evidence, "verified": verified,
              "verified_note": (f"اتأكدت: النافذة اللي قدامي عنوانها «{title}»" if verified
                                else "اتفتح، بس مقدرتش أتأكد إن النافذة اللي قدامي بتاعته")})
        return {"ok": True}

    def _write(self, step, cmd, emit) -> dict:
        n = step.number
        notes = os.path.join(self.out_dir, "notes")
        os.makedirs(notes, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = os.path.join(notes, f"note-{stamp}.txt")
        if cmd.writes == "{file}":
            cmd.writes = target
            cmd.args = [cmd.writes if a == "{file}" else a for a in cmd.args]
        if self.confirm is not None:
            if not self.confirm("write", f"كتابة ملف: {cmd.writes}", "write"):
                emit({"kind": "step_failed", "n": n, "caption": "ملغى: مفيش موافقة على كتابة الملف",
                      "reason": "مفيش موافقة، فالملف ماتكتبش."})
                return {"ok": False}
        ok, why = apps_mod.check(cmd, allow_write=True)
        if not ok:
            emit({"kind": "step_failed", "n": n, "caption": "مقدرتش أكتب الملف", "reason": why})
            return {"ok": False}
        text = step.text.split(":", 1)[1].strip() if ":" in step.text else ""
        try:
            with open(cmd.writes, "w", encoding="utf-8") as fh:
                fh.write(text)
        except OSError as exc:
            emit({"kind": "step_failed", "n": n, "caption": "مقدرتش أكتب الملف",
                  "reason": f"{type(exc).__name__}: {exc}"})
            return {"ok": False}
        # read it back: a write that was not read back is a write we do not know about
        try:
            with open(cmd.writes, encoding="utf-8") as fh:
                back = fh.read()
        except OSError as exc:
            emit({"kind": "step_failed", "n": n, "caption": "كتبت الملف ومقدرتش أقراه تاني",
                  "reason": f"{type(exc).__name__}: {exc}"})
            return {"ok": False}
        same = back == text
        emit({"kind": "step_done", "n": n, "ok": same,
              "caption": "كتبت الملف وقرأته تاني" if same else "كتبت الملف، واللي قريته مش زي اللي كتبته",
              "evidence": [f"file: {cmd.writes}", f"chars: {len(back)}"],
              "verified": same,
              "verified_note": ("اتأكدت: الملف على القرص وفيه نفس الكلام" if same
                                else "الملف اتكتب، بس اللي قريته مش مطابق")})
        return {"ok": same}

    # -------------------------------------------------------------- screen
    def _screen(self, task: str, emit, start_n: int = 1) -> dict:
        status = machine_status()
        if not status.get("model"):
            emit({"kind": "step_failed", "n": start_n,
                  "caption": "الخطوة دي على الشاشة، ومحتاجة الموديل",
                  "reason": "الموديل مش متسطّب. الأوامر المباشرة زي «افتح المفكرة» "
                            "بتشتغل من غيره، والباقي محتاج الموديل."})
            emit({"kind": "done", "ok": False})
            return {"ok": False, "reason": "model missing"}
        try:
            from .cli import (_corrections_path, _make_device, _planner, _planner_chain,
                              info_threads)
            from .agent import Agent
            from .goals import from_task
            from .securelog import SecureLog

            raw, _info = _planner(MODEL_DIR, info_threads())
            planner = _planner_chain(raw, _corrections_path(), use_retrieval=True)
            device = _make_device("windows", self.out_dir)
            secure = SecureLog(paths.run_log(self.out_dir), allow_plaintext=(os.name != "nt"))
            policy = SafetyPolicy(mode=MODE_CONFIRM, confirmer=self.confirm, secure_log=secure)
            policy.log({"event": "run_start", "task": task, "device": "windows",
                        "mode": MODE_CONFIRM, "from": "ui"})
            agent = Agent(planner, device, task, self.out_dir, max_steps=14,
                          goal=from_task(task, "", ""), guard=policy,
                          on_event=lambda ev: self._agent_event(ev, emit, start_n))
            result = agent.run()
            if hasattr(raw, "close"):
                raw.close()
        except SystemExit as exc:
            emit({"kind": "step_failed", "n": start_n, "caption": "مقدرتش أبدأ",
                  "reason": "اقفل البرنامج وافتحه تاني، وبعدين جرّب الأمر من جديد.",
                  "detail": str(exc)})
            emit({"kind": "done", "ok": False})
            return {"ok": False, "reason": str(exc)}
        except Exception as exc:
            # what he can act on, not a Python traceback: the type and the message go in
            # `detail`, which the row keeps as its tooltip
            emit({"kind": "step_failed", "n": start_n,
                  "caption": "مقدرتش أشتغل على الشاشة",
                  "reason": "جرّب تاني. لو فضل كده، اقفل البرنامج وافتحه من جديد.",
                  "detail": f"{type(exc).__name__}: {exc}"})
            emit({"kind": "done", "ok": False})
            return {"ok": False}
        ok = bool(getattr(result, "success", False))
        emit({"kind": "say", "text": str(getattr(result, "reason", "") or "")})
        emit({"kind": "done", "ok": ok})
        return {"ok": ok, "reason": str(getattr(result, "reason", ""))}

    def _agent_event(self, ev: dict, emit, offset: int = 1):
        """Turn the agent's own step events into the window's two shapes."""
        kind = ev.get("kind")
        n = int(ev.get("n", 0)) + offset - 1
        if kind == "agent_step":
            emit({"kind": "step", "n": n, "caption": ev.get("caption") or "خطوة"})
        elif kind == "agent_step_done":
            note = ev.get("note") or ""
            emit({"kind": "step_done" if ev.get("ok") else "step_failed", "n": n,
                  "ok": bool(ev.get("ok")),
                  "caption": ev.get("caption") or "خطوة",
                  "evidence": ev.get("evidence") or (),
                  "note": note,
                  "reason": note,
                  "verified": ev.get("verified"),
                  "verified_note": ev.get("verified_note") or ""})
