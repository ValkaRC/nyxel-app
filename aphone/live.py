"""Listening without pressing: the microphone stays open, and silence ends the sentence.

Three pieces, and every number this file is judged by is measured, not described:

  * the microphone runs continuously and its audio lands in a buffer,
  * Silero VAD decides where speech is - the copy faster-whisper already ships, so this
    costs no download and adds no licence,
  * an endpoint rule cuts the utterance when he has stopped talking, so nothing waits for
    a fixed recording length and nothing is cut off because he was slower than a timer.

The VAD is asked one 32 ms chunk at a time, with its state carried between chunks, which is
what makes it a stream rather than a file. `endpoint_delay` is reported in audio time: the
seconds between the last speech he produced and the moment the utterance is closed.
"""
from __future__ import annotations

import os
import sys
import time
import wave
from dataclasses import dataclass, field

import numpy as np

try:
    from .paths import app_root
    ROOT = app_root()
except Exception:                                        # noqa: BLE001
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

RATE = 16000
CHUNK = 512                     # silero v5/v6 window: 512 samples at 16 kHz
CONTEXT = 64                    # samples of the previous chunk the model also sees
FRAME_SECONDS = CHUNK / RATE    # 0.032 s


def _first_vad(folder: str) -> str:
    try:
        for name in sorted(os.listdir(folder)):
            if name.startswith("silero_vad") and name.endswith(".onnx"):
                return os.path.join(folder, name)
    except OSError:
        pass
    return ""


def vad_path() -> str:
    """The VAD model this build carries, wherever the freeze put it.

    It ships inside faster-whisper, so a machine that can hear him at all already has it.
    A frozen build does not keep the package where `__file__` says, so the bundle root is
    asked first - that is the path the frozen exe needs, and asking only the package path is
    how the first build of this feature died with "no VAD model in this build" while the
    file was sitting inside the zip.
    """
    override = os.environ.get("NYXEL_VAD", "")
    if override and os.path.isfile(override):
        return override
    # the copy this repository carries, inside the package so it is in the checkout, in the
    # source tree and in the frozen build alike: the VAD is a build dependency, not a
    # property of whatever the installer happened to pull in. Silero VAD is MIT.
    roots = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "models"),
             os.path.join(ROOT, "models")]
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        roots.append(os.path.join(meipass, "faster_whisper", "assets"))
        roots.append(os.path.join(meipass, "assets"))
    # a frozen onedir keeps the bundle beside the exe: ask there too, without trusting a
    # single convention for where the bundle root is
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    roots.append(os.path.join(exe_dir, "_internal", "faster_whisper", "assets"))
    try:
        # faster-whisper imports `av` and the hub at module scope, and this build stubs both
        # out: without the stubs the import raises and the VAD is reported missing on a
        # machine where the file is sitting right there
        from . import _stubs
        _stubs.install()
    except Exception:                                    # noqa: BLE001
        pass
    # where the package sits, without importing it: `import faster_whisper` runs `av` and
    # the hub at module scope, and on a machine that has the file but not those two the
    # import raises and the VAD looks missing
    try:
        import importlib.util
        spec = importlib.util.find_spec("faster_whisper")
        for loc in list(getattr(spec, "submodule_search_locations", []) or []):
            roots.append(os.path.join(loc, "assets"))
    except Exception:                                    # noqa: BLE001
        pass
    try:
        import faster_whisper
        here = os.path.dirname(os.path.abspath(getattr(faster_whisper, "__file__", "") or ""))
        roots.append(os.path.join(here, "assets"))
    except Exception:                                    # noqa: BLE001
        pass
    roots.append(os.path.join(ROOT, "models"))
    for folder in roots:
        found = _first_vad(folder)
        if found:
            return found
    return ""


class SileroVad:
    """One 32 ms chunk in, one speech probability out, state carried between chunks."""

    def __init__(self, path: str = ""):
        import onnxruntime

        where = path or vad_path()
        if not where:
            raise FileNotFoundError("no VAD model in this build")
        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        opts.log_severity_level = 4
        self.session = onnxruntime.InferenceSession(
            where, providers=["CPUExecutionProvider"], sess_options=opts)
        self.reset()

    def reset(self) -> None:
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros(CONTEXT, dtype=np.float32)

    def prob(self, chunk: np.ndarray) -> float:
        audio = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if audio.shape[0] != CHUNK:
            raise ValueError(f"a chunk is {CHUNK} samples, got {audio.shape[0]}")
        x = np.concatenate([self.context, audio]).reshape(1, CHUNK + CONTEXT)
        out, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        self.context = audio[-CONTEXT:]
        return float(np.asarray(out).reshape(-1)[0])


@dataclass
class Utterance:
    """What he said, as samples, and how long it took to decide he had finished."""

    audio: np.ndarray
    start_s: float
    end_s: float
    closed_at_s: float
    reason: str = "silence"          # silence | max | flush

    @property
    def seconds(self) -> float:
        return round(float(len(self.audio)) / RATE, 3)

    @property
    def endpoint_delay(self) -> float:
        """Audio seconds between his last speech and the cut. The number this file claims."""
        return round(max(0.0, self.closed_at_s - self.end_s), 3)


@dataclass
class Endpointer:
    """Speech in, finished utterances out.

    The rules are deliberately few: speech starts when the probability crosses `threshold_on`
    for `min_speech_ms` of audio, and the utterance ends after `silence_ms` of staying under
    `threshold_off`. A little audio before the onset is kept, because the first consonant of
    «افتح» is exactly what a cut would remove.

    The audio is held in a ring of the last `max_utterance_s + preroll` chunks, so the cut
    takes what it needs from history and nothing has to be sliced twice.
    """

    # measured, not guessed: at 0.5/0.35 the VAD started 0.9 s into a sentence that had
    # begun after a pause, and the first syllable was cut. At 0.3/0.2 with half a second of
    # preroll it starts where the speech starts (0.352 s) and still fires on no silence.
    threshold_on: float = 0.3
    threshold_off: float = 0.2
    silence_ms: int = 450
    min_speech_ms: int = 200
    max_utterance_s: float = 15.0
    preroll_ms: int = 500

    vad: SileroVad | None = None
    _ring: list = field(default_factory=list)      # [(frame_index, chunk)]
    _speaking: bool = False
    _first: int = 0
    _speech_frames: int = 0
    _silent_frames: int = 0
    _last_speech: int = 0
    _frames_seen: int = 0
    chunks: int = 0
    vad_seconds: float = 0.0

    def __post_init__(self):
        if self.vad is None:
            self.vad = SileroVad()

    # ---------------------------------------------------------------- helpers
    @property
    def _silence_frames(self) -> int:
        return max(1, int(round(self.silence_ms / 1000.0 / FRAME_SECONDS)))

    @property
    def _min_speech_frames(self) -> int:
        return max(1, int(round(self.min_speech_ms / 1000.0 / FRAME_SECONDS)))

    @property
    def _preroll_frames(self) -> int:
        return max(0, int(round(self.preroll_ms / 1000.0 / FRAME_SECONDS)))

    @property
    def _guard_frames(self) -> int:
        return max(1, int(round(0.1 / FRAME_SECONDS)))

    @property
    def _ring_max(self) -> int:
        return self._preroll_frames + int(round(self.max_utterance_s / FRAME_SECONDS)) + 2

    def _cut(self, now: int, reason: str) -> Utterance:
        first_keep = max(0, self._first - self._preroll_frames)
        # stop at the last speech plus a short guard: the 450 ms of silence that confirmed
        # the end is not part of what he said, and carrying it into the decoder moved the
        # words (measured: «افتح سبوتيفاي» came back as «افتح الواتساب» with it in)
        last_keep = self._last_speech + 1 + self._guard_frames
        keep = [c for (i, c) in self._ring if first_keep <= i < last_keep]
        audio = np.concatenate(keep) if keep else np.zeros(0, dtype=np.float32)
        start_s = round(first_keep * FRAME_SECONDS, 3)
        end_s = round((self._last_speech + 1) * FRAME_SECONDS, 3)
        closed_at = round((now + 1) * FRAME_SECONDS, 3)
        return Utterance(audio=audio, start_s=start_s, end_s=end_s,
                         closed_at_s=closed_at, reason=reason)

    # ------------------------------------------------------------------ feed
    def push(self, chunk: np.ndarray) -> list[Utterance]:
        """One 32 ms chunk. Returns the utterances this chunk finished (usually none)."""
        audio = np.asarray(chunk, dtype=np.float32).reshape(-1)
        t0 = time.perf_counter()
        p = self.vad.prob(audio)
        self.vad_seconds += time.perf_counter() - t0
        idx = self._frames_seen
        self._frames_seen += 1
        self.chunks += 1
        self._ring.append((idx, audio))
        if len(self._ring) > self._ring_max:
            self._ring = self._ring[-self._ring_max:]

        if not self._speaking:
            if p >= self.threshold_on:
                self._speech_frames += 1
                if self._speech_frames >= self._min_speech_frames:
                    self._speaking = True
                    self._first = idx - self._speech_frames + 1
                    self._last_speech = idx
                    self._silent_frames = 0
            else:
                self._speech_frames = 0
            return []

        if p >= self.threshold_off:
            self._silent_frames = 0
            self._last_speech = idx
        else:
            self._silent_frames += 1
            if self._silent_frames >= self._silence_frames:
                out = [self._cut(idx, "silence")]
                self._restart()
                return out
        if (idx - self._first + 1) * FRAME_SECONDS >= self.max_utterance_s:
            out = [self._cut(idx, "max")]
            self._restart()
            return out
        return []

    def flush(self) -> list[Utterance]:
        """End of stream: whatever was being said is an utterance if it had speech in it."""
        if not self._speaking:
            return []
        out = [self._cut(self._frames_seen - 1, "flush")]
        self._restart()
        return out

    def _restart(self) -> None:
        self._speaking = False
        self._speech_frames = 0
        self._silent_frames = 0
        self._ring = []
        if self.vad is not None:
            # a fresh utterance is a fresh state: the last one's tail must not colour it
            self.vad.reset()

    # ------------------------------------------------------------- reporting
    def cost(self) -> dict:
        """What the VAD itself cost, so the claim about real time is a measurement."""
        per = (self.vad_seconds / self.chunks) if self.chunks else 0.0
        return {"chunks": self.chunks, "vad_seconds": round(self.vad_seconds, 4),
                "vad_ms_per_chunk": round(per * 1000.0, 3),
                "frame_ms": round(FRAME_SECONDS * 1000.0, 1)}


# ------------------------------------------------------------------ audio io
def read_wav(path: str) -> np.ndarray:
    """16 kHz mono float32 samples. The app records this shape itself."""
    with wave.open(path) as w:
        if w.getframerate() != RATE or w.getnchannels() != 1:
            raise ValueError(f"{path} is not {RATE} Hz mono")
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def normalise(samples: np.ndarray, target_peak_dbfs: float = -3.0,
              max_gain_db: float = 24.0) -> np.ndarray:
    """Lift a quiet recording to the level the decoders were measured at, without clipping.

    The fast decoder still read the right words 36 dB down (an RMS of -53 dBFS), so this is
    not what makes a decoder fail; it is what stops a distant microphone from being the
    reason. A recording that is already loud is never turned down, and the gain is capped, so
    the only thing this can do to a good clip is nothing.
    """
    audio = np.asarray(samples, dtype=np.float32)
    if audio.size == 0:
        return audio
    peak = float(np.abs(audio).max())
    if peak <= 1e-6:
        return audio
    want = 10.0 ** (target_peak_dbfs / 20.0)
    gain = min(want / peak, 10.0 ** (max_gain_db / 20.0))
    if gain <= 1.0:
        return audio
    return np.clip(audio * gain, -1.0, 1.0)


def write_wav(samples: np.ndarray, path: str) -> str:
    data = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((data * 32767.0).astype(np.int16).tobytes())
    return path


def normalise_file(path: str) -> str:
    """Lift a recording in place, before anything decodes it.

    The same rule as `normalise`, applied where a wav is already on disk. This module is the
    only one that reads samples, so the recorder stays free of any numeric library, which is
    what the recording test has always required.
    """
    try:
        audio = read_wav(path)
    except Exception:                                    # noqa: BLE001
        return path
    lifted = normalise(audio)
    if np.array_equal(lifted, audio):
        return path
    return write_wav(lifted, path)


def feed(samples: np.ndarray, endpointer: Endpointer) -> list[Utterance]:
    """Push a whole buffer through the endpointer the way the microphone would."""
    out: list[Utterance] = []
    usable = (len(samples) // CHUNK) * CHUNK
    for i in range(0, usable, CHUNK):
        out.extend(endpointer.push(samples[i:i + CHUNK]))
    out.extend(endpointer.flush())
    return out


class LiveStream:
    """The microphone, open, feeding the endpointer on its own thread.

    `on_utterance(utterance)` is called from that thread for each finished sentence. The
    stream is stopped by `stop()`, which also flushes what was being said.
    """

    def __init__(self, on_utterance, endpointer: Endpointer | None = None,
                 device=None, blocksize: int = CHUNK):
        self.on_utterance = on_utterance
        self.endpointer = endpointer or Endpointer()
        self.device = device
        self.blocksize = blocksize
        self._stream = None
        self._leftover = np.zeros(0, dtype=np.float32)
        self.errors: list[str] = []

    def start(self) -> "LiveStream":
        import sounddevice as sd

        def on_audio(indata, _frames, _time_info, status):   # noqa: ANN001
            try:
                audio = np.asarray(indata, dtype=np.float32).reshape(-1)
                if self._leftover.size:
                    audio = np.concatenate([self._leftover, audio])
                usable = (audio.size // CHUNK) * CHUNK
                self._leftover = audio[usable:]
                for i in range(0, usable, CHUNK):
                    for utt in self.endpointer.push(audio[i:i + CHUNK]):
                        self.on_utterance(utt)
            except Exception as exc:                          # noqa: BLE001
                self.errors.append(f"{type(exc).__name__}: {exc}")

        self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                      blocksize=self.blocksize, device=self.device,
                                      callback=on_audio)
        self._stream.start()
        return self

    def stop(self) -> None:
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        finally:
            self._stream = None
            for utt in self.endpointer.flush():
                try:
                    self.on_utterance(utt)
                except Exception as exc:                      # noqa: BLE001
                    self.errors.append(f"{type(exc).__name__}: {exc}")

    @property
    def running(self) -> bool:
        return self._stream is not None
