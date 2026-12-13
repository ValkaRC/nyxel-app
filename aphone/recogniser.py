"""The smallest thing the window needs from a recogniser.

The window must not know which recogniser answered. It hands a wav to listen() and
gets back one object: the words, how sure it was, and whether the engine may act on
them. Our own closed decoder satisfies this today; a general Arabic recogniser can
satisfy it tomorrow, with no change in the engine and none in the window.

Nothing recogniser-specific may cross this line. If a caller needs to know which
implementation produced the words, the interface is wrong.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field


@dataclass
class Heard:
    """What one utterance turned into."""

    text: str = ""
    confidence: float | None = None    # the recogniser's own number; not comparable across engines
    act: bool = False
    needs_confirm: bool = False
    message: str = ""
    confirm: str = ""
    can_repeat: bool = True
    action: tuple | None = None
    raw: dict = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        """Words the engine may be given: it heard something, and it may act or ask."""
        return bool(self.text) and (self.act or self.needs_confirm)


class Recogniser:
    """One method. A recogniser that cannot answer it is not a recogniser."""

    name = "recogniser"

    def listen(self, wav: str) -> Heard:
        raise NotImplementedError

    def phrases(self) -> list[str]:
        return []


class CommandClient(Recogniser):
    """Our own closed decoder, through ar_eg_voice. The only place that name appears."""

    name = "ar_eg_voice"

    def __init__(self, base_ckpt: str = "", workdir: str = "", phrases=None):
        from ar_eg_voice.runtime import CommandRunner

        self.runner = CommandRunner(base_ckpt, workdir, backend="onnx")
        self._phrases = list(phrases or [])

    def phrases(self) -> list[str]:
        return list(self._phrases)

    def listen(self, wav: str) -> Heard:
        v = self.runner.listen(wav, self._phrases) or {}
        known = bool(v.get("margin_known", True))
        return Heard(text=str(v.get("heard") or ""),
                     confidence=(v.get("margin") if known else None),
                     act=bool(v.get("act")),
                     needs_confirm=bool(v.get("needs_confirm")),
                     message=str(v.get("message") or ""),
                     confirm=str(v.get("confirm") or ""),
                     can_repeat=bool(v.get("can_repeat", True)),
                     action=v.get("action"),
                     raw=dict(v))


def for_this_machine(base_ckpt: str = "", workdir: str = "") -> Recogniser:
    """The recogniser this machine has, chosen here and nowhere else.

    A machine with the general model installed uses it; one without falls back to the
    closed-vocabulary client. The caller gets one interface either way, and the engine
    and the window cannot tell which answered.
    """
    phrases = []
    try:
        from ar_eg_voice.enrolment import HELD_OUT, PROMPTS

        phrases = list(PROMPTS) + list(HELD_OUT)
    except Exception:                                    # noqa: BLE001
        phrases = []
    where = asr_dir()
    if where and os.path.isdir(where):
        return WhisperRecogniser(where, phrases)
    return CommandClient(base_ckpt, workdir, phrases)


# The kinds that must ask before they act. This is not a second list: the wheel that
# decides has one list (ar_eg_voice.mirror.DESTRUCTIVE_KINDS, which runtime's
# CONFIRM_ALWAYS is built from), and it is read here rather than re-declared. The
# fallback is for a machine where the wheel cannot be imported at all; a test compares
# it to the wheel's own set, so it cannot drift the way lock did.
_FALLBACK_DESTRUCTIVE = frozenset({"close_app", "close_file", "write_file", "delete_file",
                                   "end_process", "lock"})


def destructive_kinds() -> frozenset:
    """Which action kinds must ask, from the thing that enforces the rule."""
    try:
        from ar_eg_voice.mirror import DESTRUCTIVE_KINDS

        return frozenset(DESTRUCTIVE_KINDS)
    except Exception:                                    # noqa: BLE001
        return _FALLBACK_DESTRUCTIVE


def _samples(path: str):
    """A wav as float32 samples at 16 kHz, the shape faster-whisper wants."""
    import wave

    import numpy as np

    try:
        with wave.open(path) as w:
            rate, n, width, channels = (w.getframerate(), w.getnframes(), w.getsampwidth(),
                                        w.getnchannels())
            raw = w.readframes(n)
    except Exception:                                # noqa: BLE001
        # not a file this can read: hand it over untouched and let the caller's decoder
        # deal with it, which is what a build with `av` in it does anyway
        return path
    if width != 2:
        raise ValueError("only 16-bit wav is read here")
    a = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        a = a.reshape(-1, channels).mean(axis=1)
    if rate != 16000:
        m = int(len(a) * 16000 / rate)
        idx = np.clip(np.arange(m) * rate / 16000, 0, len(a) - 1)
        i0 = idx.astype(int)
        f = idx - i0
        a = a[i0] * (1 - f) + a[np.minimum(i0 + 1, len(a) - 1)] * f
    return a


class WhisperRecogniser(Recogniser):
    """A general Arabic recogniser, behind the same one method.

    whisper-small fine-tuned on thirteen Arabic dialects, converted to CTranslate2 int8.
    It is built once and stays resident for the life of the process: whisper encodes a
    fixed thirty-second window, so the window is the price of a press, and paying the
    model load on top of it per press is the difference between an assistant and a form.

    It decides nothing about safety. It hands over the words and how much of them the
    grammar could explain; the engine's own gates decide what may run.
    """

    name = "whisper-dialectal"
    # The verb is not in the audio for this model: his closes come back as opens (0 of 8
    # heard right), so no threshold can fix it. Any open that has a close twin in the
    # command set asks which he meant; the wheel's own guard, at its widest scope. The
    # wheel's runtime applies this to its own decoder only, so the layer applies it here.
    mirror_scope = "list"

    def __init__(self, model_dir: str, phrases=None, cpu_threads: int = 0, beam: int = 2):
        import os

        from . import _stubs

        # a build without the audio decoder and the hub still imports faster-whisper,
        # because this app never asks it to decode a container or download a model
        _stubs.install()
        from faster_whisper import WhisperModel

        self.model_dir = model_dir
        self.beam = int(beam)
        self.cpu_threads = int(cpu_threads or (os.cpu_count() or 1))
        self._phrases = [p for p in (phrases or []) if p]
        t0 = time.perf_counter()
        self.model = WhisperModel(model_dir, device="cpu", compute_type="int8",
                                  cpu_threads=self.cpu_threads, num_workers=1)
        # whisper's load is lazy: the numbers here are what the constructor cost, and
        # the first decode pays the rest, which is why the proof reports both
        self.load_seconds = round(time.perf_counter() - t0, 3)

    def phrases(self) -> list[str]:
        return list(self._phrases)

    def listen(self, wav: str) -> Heard:
        t0 = time.perf_counter()
        # samples, not a path: faster-whisper decodes a path with ffmpeg through `av`, and
        # this app records 16 kHz mono itself. Handing it the samples keeps the decoder out
        # of the download and the arithmetic identical.
        segs, _info = self.model.transcribe(
            _samples(wav), language="ar", beam_size=self.beam, temperature=0.0,
            condition_on_previous_text=False, without_timestamps=True,
            initial_prompt="، ".join(self._phrases) or None)
        text = " ".join(s.text.strip() for s in segs).strip()
        seconds = round(time.perf_counter() - t0, 3)
        # a whisper on a quiet recording hallucinates, and it hallucinates in Latin: "III"
        # is not Arabic and is not something he said. Kept in raw as evidence, never read
        # back to him as his own words.
        letters = sum(1 for ch in text if "\u0600" <= ch <= "\u06ff")
        if letters < 2:
            heard = Heard(text="", confidence=0.0,
                          raw={"seconds": seconds, "transcript": text,
                               "rejected": "no arabic letters", "cpu_threads": self.cpu_threads})
            heard.message = "معلش، مفهمتش."
            return heard
        words, coverage = _explain(text)
        heard = Heard(text=words, confidence=coverage, raw={"seconds": seconds, "transcript": text,
                                                           "cpu_threads": self.cpu_threads})
        # a sentence the grammar cannot account for is not a command, however clear the
        # transcript: hearing him and guessing at him are different things
        if not words or coverage < _MIN_COVERAGE:
            heard.text = ""
            heard.act = False
            heard.needs_confirm = False
            heard.message = "معلش، مفهمتش."
            return heard
        kind, slots = _action_of(words)
        heard.action = (kind, dict(slots or {}))
        # A send is as irreversible as a close and it carries his name, so it asks. The
        # grammar binds whatever is left of the sentence into the contact slot, which
        # makes "ابعت" in ordinary speech look like a command with a contact; a contact
        # that is a whole sentence is not a contact, so it is refused outright instead.
        if kind in _CONTACT_KINDS:
            problem = _contact_problem(slots.get("contact") or "")
            if problem:
                heard.text = ""
                heard.act = False
                heard.needs_confirm = False
                heard.raw["contact_reject"] = problem
                heard.message = ("مش عارف أبعت لمين. قول اسم حد." if kind == "send_message"
                                 else "مش عارف أكلم مين. قول اسم حد.")
                return heard
        if kind in destructive_kinds() or kind in ASK_FIRST:
            heard.needs_confirm = True
            heard.confirm = f"أعمل {words}؟"
            heard.message = heard.confirm
            return heard
        twin = self._twin_of(words)
        if twin is None:
            heard.text = ""
            heard.act = False
            heard.needs_confirm = False
            heard.message = "مش متأكد سمعت إيه."
            return heard
        if twin:
            # asked, never acted on: nothing is handed to the engine
            heard.raw["mirror"] = [words, twin]
            heard.text = ""
            heard.act = False
            heard.needs_confirm = False
            heard.message = _mirror_question(words, twin)
            return heard
        heard.act = True
        heard.confirm = f"أعمل {words}؟"
        heard.message = heard.confirm
        return heard

    def _twin_of(self, words: str):
        """The same command in the opposite direction, "" when there is none, and None
        when the wheel that knows cannot be asked: failing closed, not open."""
        if self.mirror_scope == "off":
            return ""
        try:
            from ar_eg_voice.mirror import kind_of, twin
            other = twin(words, self._phrases, None, self.mirror_scope) or ""
            # ask only where the wrong direction cannot be taken back: a close, a lock.
            # Volume up against down is reversible, so it acts.
            if other and kind_of(other) not in destructive_kinds():
                return ""
            return other
        except Exception:                                # noqa: BLE001
            return None


def _mirror_question(words: str, other: str) -> str:
    try:
        from ar_eg_voice.mirror import question
        return question(words, other)
    except Exception:                                    # noqa: BLE001
        return f"{words} ولا {other}؟"


_MIN_COVERAGE = 0.5


def _explain(text: str) -> tuple[str, float]:
    """The words the grammar can account for, and how much of the sentence that is.

    A sentence the grammar cannot explain is not a command however confidently it was
    transcribed: that is the difference between hearing him and guessing at him.
    """
    clean = "".join(ch for ch in (text or "") if ch not in "؟?!.،,؛;:\"'")
    clean = " ".join(clean.split())
    if not clean:
        return "", 0.0
    try:
        from ar_eg_voice.grammar import parse
    except Exception:                                    # noqa: BLE001
        return clean, 0.0
    parses = parse(clean)
    if not parses:
        return "", 0.0
    best = max(parses, key=lambda p: (p.coverage, -p.bind_cost))
    if best.coverage < _MIN_COVERAGE:
        return "", round(best.coverage, 3)
    return clean, round(best.coverage, 3)


# A contact is a name or a number, not a sentence. Beyond this it is the rest of what he
# said, and the grammar binding it as a contact is the bug this guards.
MAX_CONTACT_TOKENS = 3
_CONTACT_KINDS = frozenset({"send_message", "call"})

# The rule the guard rests on: sending, calling, closing and locking ask first; opening acts.
# Closing and locking come from the wheel's own list (destructive_kinds). Send and call are
# added here, because a wrong one leaves his phone exactly like a wrong close does: it goes
# out as him and cannot be taken back.
ASK_FIRST = frozenset({"send_message", "call"})


def _action_of(text: str):
    """The kind and slots of the best parse, or ("", {}) when the grammar finds none."""
    try:
        from ar_eg_voice.grammar import parse

        parses = parse(text)
    except Exception:                                    # noqa: BLE001
        return "", {}
    if not parses:
        return "", {}
    best = max(parses, key=lambda p: (p.coverage, -p.bind_cost))
    return getattr(best.action, "kind", "") or "", dict(getattr(best.action, "slots", {}) or {})


# Words that are never part of somebody's name. A contact slot holding one of them is
# the rest of a sentence, not a person, however few words it is.
_NON_NAME = frozenset({
    "بكره", "النهارده", "النهاردة", "امبارح", "الصبح", "بليل", "دلوقتي",
    "ده", "دي", "دول", "سمحت", "فضلك", "يعني", "كمان", "تاني", "حاجه", "حاجة", "كله",
})


def _contact_problem(contact: str) -> str:
    """Why this contact slot cannot be a contact, or "" when it can."""
    toks = [t for t in (contact or "").split() if t]
    if not toks:
        return "no contact"
    if len(toks) > MAX_CONTACT_TOKENS:
        return f"{len(toks)} tokens, not a contact"
    bad = [t for t in toks if t in _NON_NAME]
    if bad:
        return f"not a name: {' '.join(bad)}"
    return ""


from .paths import app_root

ROOT = app_root()

# the folder the voice model ships in, and the one file that proves it is a model
ASR_FOLDER = "whisper-small-arabic-dialectal-v2-ct2-int8"
ASR_FILE = "model.bin"


def _looks_like_model(path: str) -> bool:
    return os.path.isdir(path) and os.path.isfile(os.path.join(path, ASR_FILE))


def asr_dir(root: str = "") -> str:
    """Where the general recogniser's model lives, if this machine has one.

    Three answers, in this order: what the environment names, the folder the sheet tells
    him to make, and any single folder under models\\ that carries a model.bin. The middle
    one is the one that matters: the sheet has always said "put the folder in models\\" and
    until now nothing read it there, so a person who followed the sheet got the small mode
    and no explanation.
    """
    # a deliberate switch for running the fallback: the small mode is what a machine
    # without the model actually has, and a proof of it has to be able to ask for it
    if os.environ.get("NYXEL_NO_GENERAL_ASR") == "1":
        return ""
    # an environment variable that names a folder is a decision, not a guess: it is used
    # as given, whether or not it has a model.bin, because the person who set it meant it
    where = os.environ.get("NYXEL_ASR_DIR", "")
    if where and os.path.isdir(where):
        return where
    base = os.path.join(root or ROOT, "models")
    named = os.path.join(base, ASR_FOLDER)
    if _looks_like_model(named):
        return named
    try:
        found = [os.path.join(base, n) for n in sorted(os.listdir(base))
                 if _looks_like_model(os.path.join(base, n))]
    except OSError:
        return ""
    # two models side by side is a question, not a default: pick nothing rather than the
    # alphabetically first one and call it the model he meant
    return found[0] if len(found) == 1 else ""
