"""Arabic voice in and out, with no network at any point.

Out: the voices Windows already ships, spoken through SAPI (pyttsx3). If the
machine has no Arabic voice installed, the module says so and stays silent
instead of speaking broken Arabic in an English voice.

In: Vosk with a small Arabic model, fed 16 kHz mono WAV. If the model is not on
disk, the module reports itself unavailable; it never falls back to a cloud
service.
"""
from __future__ import annotations

import json
import os
import time

# Windows ships these for Arabic; Egypt first, then the MSA voices.
AR_VOICE_HINTS = ("egypt", "ar-eg", "saudi", "ar-sa", "arabic", "العربية", "ar-")


class VoiceUnavailable(RuntimeError):
    """The offline voice stack is not usable on this machine."""


def _rank(name: str) -> int:
    low = name.lower()
    if not any(h in low or h in name for h in AR_VOICE_HINTS):
        return 0
    if "egypt" in low or "ar-eg" in low:
        return 3
    if "saudi" in low or "ar-sa" in low:
        return 2
    return 1


def pick_arabic_voice(names: list[str]) -> str | None:
    """Choose the best Arabic voice out of the installed SAPI voices."""
    scored = [(_rank(n), n) for n in names]
    scored = [s for s in scored if s[0] > 0]
    if not scored:
        return None
    scored.sort(key=lambda s: (-s[0], s[1]))
    return scored[0][1]


class Speaker:
    """Speaks Arabic out loud, or reports why it cannot."""

    def __init__(self, engine=None, rate: int = 165, log_path: str | None = None):
        self._engine = engine
        self.rate = rate
        self.log_path = log_path
        self.voice_name: str | None = None
        self.error = ""

    # ------------------------------------------------------------------ setup
    def _ensure(self):
        if self._engine is not None:
            return self._engine
        try:
            import pyttsx3
        except Exception as exc:  # pragma: no cover - depends on the machine
            raise VoiceUnavailable(f"pyttsx3 not available: {exc}") from exc
        try:
            eng = pyttsx3.init()
        except Exception as exc:  # pragma: no cover
            raise VoiceUnavailable(f"no speech engine: {exc}") from exc
        voices = []
        try:
            voices = [v.name for v in eng.getProperty("voices")]
        except Exception:
            voices = []
        name = pick_arabic_voice(voices)
        if name:
            try:
                for v in eng.getProperty("voices"):
                    if v.name == name:
                        eng.setProperty("voice", v.id)
                        break
                eng.setProperty("rate", self.rate)
            except Exception as exc:  # pragma: no cover
                raise VoiceUnavailable(f"could not select voice: {exc}") from exc
        self.voice_name = name
        self._engine = eng
        if not name:
            raise VoiceUnavailable(
                "no Arabic voice installed. Windows: Settings > Time & Language > "
                "Speech > Add voices > Arabic (Egypt)."
            )
        return eng

    @property
    def available(self) -> bool:
        try:
            self._ensure()
            return True
        except VoiceUnavailable as exc:
            self.error = str(exc)
            return False

    # ------------------------------------------------------------------- speak
    def speak(self, text: str) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        try:
            eng = self._ensure()
            eng.say(text)
            eng.runAndWait()
            ok, err = True, ""
        except Exception as exc:
            ok, err = False, str(exc)
            self.error = err
        self._log({"event": "speak", "ok": ok, "chars": len(text),
                   "voice": self.voice_name, "error": err})
        return ok

    def _log(self, rec: dict) -> None:
        if not self.log_path:
            return
        rec["ts"] = time.time()
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass


# --------------------------------------------------------------------- speech in
VOSK_HINTS = ("vosk-model-small-ar", "vosk-model-ar")


def find_vosk_model(root: str) -> str | None:
    """Find an Arabic Vosk model directory under root, smallest first."""
    if not root or not os.path.isdir(root):
        return None
    found = []
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if os.path.isdir(path) and any(h in name for h in VOSK_HINTS):
            found.append(path)
    if not found:
        return None
    found.sort(key=lambda p: ("small" not in os.path.basename(p), len(p)))
    return found[0]


def join_parts(parts: list[str]) -> str:
    return " ".join(p.strip() for p in parts if p and p.strip()).strip()


class Transcriber:
    """Turns a WAV file of spoken Arabic into text, offline."""

    def __init__(self, model_dir: str | None = None, model_root: str = "models"):
        self.model_dir = model_dir or find_vosk_model(model_root)
        self.model_root = model_root
        self._model = None
        self.error = ""

    @property
    def available(self) -> bool:
        if not self.model_dir:
            self.error = ("no Arabic speech model found. Run the installer, or put "
                          "vosk-model-small-ar in the models folder.")
            return False
        try:
            import vosk  # noqa: F401
        except Exception as exc:
            self.error = f"vosk not installed: {exc}"
            return False
        return True

    def transcribe(self, wav_path: str, sample_rate: int = 16000) -> str:
        if not self.available:
            raise VoiceUnavailable(self.error)
        import wave

        import vosk

        if not os.path.exists(wav_path):
            raise VoiceUnavailable(f"no such file: {wav_path}")
        if self._model is None:
            vosk.SetLogLevel(-1)
            self._model = vosk.Model(self.model_dir)
        with wave.open(wav_path, "rb") as wf:
            if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
                raise VoiceUnavailable("expected 16-bit mono WAV")
            rate = wf.getframerate()
            rec = vosk.KaldiRecognizer(self._model, rate)
            parts = []
            while True:
                data = wf.readframes(4000)
                if not data:
                    break
                if rec.AcceptWaveform(data):
                    parts.append(json.loads(rec.Result()).get("text", ""))
            parts.append(json.loads(rec.FinalResult()).get("text", ""))
        return join_parts(parts)


def voice_status(root: str = "models") -> dict:
    """What works right now, for the doctor command and the selftest."""
    sp = Speaker()
    tr = Transcriber(model_root=root)
    return {
        "tts_available": sp.available,
        "tts_voice": sp.voice_name,
        "tts_error": sp.error,
        "stt_available": tr.available,
        "stt_model": tr.model_dir,
        "stt_error": tr.error,
    }
