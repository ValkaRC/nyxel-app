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

import json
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
    def level_dbfs(self) -> float:
        """The peak of this sentence as the device delivered it, before any gain."""
        audio = np.asarray(self.audio, dtype=np.float32)
        peak = float(np.abs(audio).max()) if audio.size else 0.0
        return round(20.0 * float(np.log10(peak)), 1) if peak > 0 else -120.0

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
    # anything shorter than this is a door, a chair or a breath, not a sentence. Dropping it
    # silently is the difference between "it answers when I speak" and a stream of «مفهمتش»
    min_utterance_s: float = 0.35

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

    def _too_short(self) -> bool:
        spoken = (self._last_speech - self._first + 1) * FRAME_SECONDS
        return spoken < self.min_utterance_s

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
                if self._too_short():
                    self._restart()
                    return []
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
LAST_GOOD_DEVICE = None      # the last input index that proved it delivers sound


def _state_dir() -> str:
    try:
        from .paths import app_root, log_dir
        folder = log_dir(app_root())
        os.makedirs(folder, exist_ok=True)
        probe = os.path.join(folder, ".w")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("x")
        os.remove(probe)
        return folder
    except Exception:                                    # noqa: BLE001
        import tempfile
        return os.path.join(tempfile.gettempdir(), "nyxel")


def settings_path() -> str:
    try:
        from .paths import app_root
        return os.path.join(app_root(), "mic.json")
    except Exception:                                    # noqa: BLE001
        return os.path.join(os.path.expanduser("~"), ".nyxel-mic.json")


def saved_device() -> int | None:
    """The microphone he picked, if he picked one and it still exists."""
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        index = data.get("device_index")
        return int(index) if index is not None else None
    except Exception:                                    # noqa: BLE001
        return None


def save_device(index, name: str = "") -> None:
    try:
        with open(settings_path(), "w", encoding="utf-8") as fh:
            json.dump({"device_index": index, "name": name}, fh, ensure_ascii=True)
    except Exception:                                    # noqa: BLE001
        pass


def probe_levels(seconds: float = 0.6, sd=None) -> list[dict]:
    """What each input actually delivers, one at a time: index, name, peak dBFS.

    A machine can have a headset, a webcam and a dock, and the Windows default can be the
    one that hands back nothing. Measuring each is the only way to pick the one that hears.
    """
    if sd is None:
        import sounddevice as sd
    rows = []
    for dev in input_devices(sd):
        index = dev["index"]
        row = {"index": index, "name": dev["name"], "default": dev["default"],
               "dbfs": -120.0, "error": ""}
        rate = pick_rate(sd, index)
        if rate is None:
            row["error"] = "مش بيقبل تسجيل"
            rows.append(row)
            continue
        try:
            data = sd.rec(int(rate * float(seconds)), samplerate=rate, channels=1,
                          dtype="float32", device=index)
            sd.wait()
            audio = resample(np.asarray(data, dtype=np.float32).reshape(-1), rate)
            peak = float(np.abs(audio).max()) if audio.size else 0.0
            row["dbfs"] = round(20.0 * float(np.log10(peak)), 1) if peak > 0 else -120.0
        except Exception as exc:                          # noqa: BLE001
            row["error"] = f"{type(exc).__name__}"
        rows.append(row)
    return rows


def best_device(rows: list[dict]) -> int | None:
    """The input with the most signal, falling back to the Windows default, then None."""
    live_rows = [r for r in rows if not r.get("error") and r["dbfs"] > -70.0]
    if live_rows:
        return int(max(live_rows, key=lambda r: r["dbfs"])["index"])
    usable = [r for r in rows if not r.get("error")]
    if usable:
        for row in usable:
            if row.get("default"):
                return int(row["index"])
        return int(usable[0]["index"])
    return None


def resample(audio: np.ndarray, src_rate: int, dst_rate: int = RATE) -> np.ndarray:
    """Linear resample. A device that only runs at 48 kHz is not a reason to hear nothing."""
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if src_rate == dst_rate or audio.size == 0:
        return audio
    n = max(1, int(round(audio.size * dst_rate / float(src_rate))))
    old_x = np.linspace(0.0, 1.0, audio.size, endpoint=False)
    new_x = np.linspace(0.0, 1.0, n, endpoint=False)
    return np.interp(new_x, old_x, audio).astype(np.float32)


def _device_name(sd, index) -> str:
    try:
        return str(sd.query_devices(index, kind="input").get("name", ""))
    except Exception:                                    # noqa: BLE001
        return ""


def pick_rate(sd, device) -> int | None:
    """16 kHz when the device accepts it, otherwise the device's own rate, else None.

    Asking a 48 kHz-only device for 16 kHz is a capture that either refuses to open or
    opens and hands back nothing, and both look to him like a microphone that is broken.
    """
    for rate in (RATE,):
        try:
            sd.check_input_settings(device=device, samplerate=rate, channels=1,
                                    dtype="float32")
            return rate
        except Exception:                                # noqa: BLE001
            continue
    try:
        info = sd.query_devices(device, kind="input")
        rate = int(info.get("default_samplerate") or 48000)
        sd.check_input_settings(device=device, samplerate=rate, channels=1,
                                dtype="float32")
        return rate
    except Exception:                                    # noqa: BLE001
        return None


def record_any(seconds: float = 3.0) -> str:
    """Record from the first input that actually delivers sound, and say which failed.

    Windows can list a headset, a webcam and a dock, and the one the program opens by
    default can be a device that returns exact zeros while Windows' own recorder works on
    another. So: try each input, keep the first one with real samples in it, and remember
    it for the next recording.
    """
    global LAST_GOOD_DEVICE
    import tempfile
    import sounddevice as sd

    order = []
    if LAST_GOOD_DEVICE is not None:
        order.append(LAST_GOOD_DEVICE)
    order += [d["index"] for d in input_devices(sd)]
    if not order:
        raise RuntimeError("مفيش مايك على الجهاز")
    failed = []
    for index in order:
        rate = pick_rate(sd, index)
        if rate is None:
            failed.append(_device_name(sd, index) or str(index))
            continue
        try:
            data = sd.rec(int(rate * float(seconds)), samplerate=rate, channels=1,
                          dtype="float32", device=index)
            sd.wait()
        except Exception as exc:                          # noqa: BLE001
            failed.append(f"{_device_name(sd, index)} ({type(exc).__name__})")
            continue
        audio = resample(np.asarray(data, dtype=np.float32).reshape(-1), rate)
        if looks_dead(audio):
            failed.append(_device_name(sd, index) or str(index))
            continue
        out_dir = os.path.join(tempfile.gettempdir(), "nyxel-clips")
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, "clip-%d-%d.wav" % (int(time.time()), index or 0))
        write_wav(normalise(audio), path)
        LAST_GOOD_DEVICE = index
        return path
    raise RuntimeError("المايك مش بيوصل صوت. جرّب: " + " / ".join(failed[:3]))


def input_devices(sd=None) -> list[dict]:
    """Every microphone this machine has, by index and name, with the default marked.

    He cannot pick the right microphone if the program never says which ones exist, and a
    machine with a headset, a webcam and a dock has three inputs and one right answer.
    """
    try:
        if sd is None:
            import sounddevice as sd
        found = []
        default_index = None
        try:
            default_index = sd.default.device[0]
        except Exception:                                # noqa: BLE001
            default_index = None
        for i, dev in enumerate(sd.query_devices()):
            if int(dev.get("max_input_channels") or 0) <= 0:
                continue
            found.append({"index": i, "name": str(dev.get("name") or f"مايك {i}"),
                          "default": i == default_index})
        return found
    except Exception:                                    # noqa: BLE001
        return []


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
    # the loudest sample is not the voice: the cut at the start of an utterance leaves a
    # click, and a gain set by that click leaves the words quiet. Spikes far above the
    # 99th percentile are treated as clicks: the gain is measured on the recording with
    # them limited, so a loud recording is still left alone and a quiet one with a click
    # is lifted.
    level = float(np.percentile(np.abs(audio), 99.0)) if audio.size > 100 else peak
    ceiling = max(level * 4.0, 1e-6)
    limited = np.clip(audio, -ceiling, ceiling) if ceiling < peak else audio
    measured = float(np.abs(limited).max())
    want = 10.0 ** (target_peak_dbfs / 20.0)
    gain = min(want / max(measured, 1e-6), 10.0 ** (max_gain_db / 20.0))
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


def file_is_dead(path: str) -> bool:
    """True when a recorded wav holds nothing at all. False when it cannot be read."""
    try:
        audio = read_wav(path)
    except Exception:                                    # noqa: BLE001
        return False
    return looks_dead(audio)


def looks_dead(samples: np.ndarray) -> bool:
    """True when a recording is exactly nothing, which is a device problem, not a whisper."""
    audio = np.asarray(samples, dtype=np.float32)
    return audio.size == 0 or float(np.abs(audio).max()) < 1e-7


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

    Two threads and no work in the audio callback. The callback copies the block, asks the
    endpointer whether a sentence just ended, and puts it on a queue; a worker does the
    writing and the decoding. A callback that decodes is a callback that overruns, and an
    overrun is how the stream died on his machine: the microphone closed and reopened and
    nothing was ever acted on.
    """

    def __init__(self, on_utterance, endpointer: Endpointer | None = None,
                 device=None, blocksize: int = CHUNK):
        import queue
        import threading

        self.on_utterance = on_utterance
        self.endpointer = endpointer or Endpointer()
        self.device = device
        self.blocksize = blocksize
        self.queue = queue.Queue(maxsize=16)
        self.errors: list[str] = []
        self.level_dbfs = -120.0        # what the microphone is hearing, right now
        self.silent_seconds = 0.0       # how long the device has handed back exact zeros
        self.blocks = 0
        self.overflows = 0
        self.dropped = 0
        self.device_name = ""
        self.device_index = None
        self.devices: list[dict] = []
        self.keep_seconds = 5.0        # the raw stream, kept so the fault can be measured
        self.keep: list = []           # blocks of raw audio, before any gain or resample
        self.last_wav = ""             # where the kept seconds were last written
        self.samplerate = RATE
        self.tried: list[str] = []
        self.locked = False            # a device proved it delivers, stop looking
        self.dead = False              # every input was tried and none delivered
        self.last_error = ""
        self.scan = True
        self._candidates: list = []
        self._sd = None
        self._stream = None
        self._leftover = np.zeros(0, dtype=np.float32)
        self._worker = None
        self._stop = threading.Event()
        self._threading = threading

    def start(self) -> "LiveStream":
        import sounddevice as sd

        self._sd = sd
        self.devices = input_devices(sd)
        if self.device is None:
            # his choice first, then whatever the machine reports as default, then the rest
            chosen = saved_device()
            if chosen is not None and any(d["index"] == chosen for d in self.devices):
                self.device = chosen
        if self.device is not None:
            self._candidates = [self.device]
        else:
            # the default first, then every other input: a machine whose default input is
            # a device that hands back zeros still has a working microphone on it
            order = [d["index"] for d in self.devices if d["default"]]
            order += [d["index"] for d in self.devices if not d["default"]]
            self._candidates = order or [None]
        if not self._open_next():
            raise RuntimeError(self.last_error or "مقدرتش أفتح المايك")
        self._worker = self._threading.Thread(target=self._consume, daemon=True)
        self._worker.start()
        if self.scan and len(self._candidates) > 0:
            self._supervisor = self._threading.Thread(target=self._supervise, daemon=True)
            self._supervisor.start()
        return self

    def _open_next(self) -> bool:
        """Open the next candidate input, at a rate it accepts, and name it."""
        sd = self._sd
        while self._candidates:
            index = self._candidates.pop(0)
            rate = pick_rate(sd, index)
            if rate is None:
                self.last_error = f"المايك {_device_name(sd, index) or index} مش بيقبل تسجيل"
                self.tried.append(_device_name(sd, index) or str(index))
                continue
            try:
                stream = sd.InputStream(
                    samplerate=rate, channels=1, dtype="float32",
                    blocksize=self.blocksize if rate == RATE else 0,
                    device=index, callback=self._on_audio)
                stream.start()
            except Exception as exc:                      # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                self.tried.append(_device_name(sd, index) or str(index))
                continue
            self._stream = stream
            self.opened_with = {"device": _device_name(sd, index) or str(index),
                                "device_index": index, "samplerate": rate,
                                "channels": 1, "dtype": "float32",
                                "blocksize": self.blocksize if rate == RATE else 0,
                                "resampled": rate != RATE}
            self.samplerate = rate
            self.device_index = index if isinstance(index, int) else None
            self.device_name = _device_name(sd, index) or (
                "الافتراضي" if index is None else str(index))
            self.silent_seconds = 0.0
            self.level_dbfs = -120.0
            return True
        return False

    def _supervise(self) -> None:
        """A microphone that delivers nothing for two seconds is replaced by the next one.

        This is the defect that cost him an hour: the app opened one input, that input
        handed back exact zeros, and nothing anywhere said so. Switching is silent on
        purpose - the window shows the name of the device that ended up open.
        """
        while not self._stop.is_set():
            self._stop.wait(0.25)
            if self._stop.is_set():
                break
            if self.locked or self.dead or not self._candidates:
                continue
            if self.silent_seconds < 2.0 or self._stream is None:
                continue
            self.tried.append(self.device_name or str(self.device_index))
            old, self._stream = self._stream, None
            try:
                old.stop()
                old.close()
            except Exception:                             # noqa: BLE001
                pass
            if not self._open_next():
                self.dead = True
                break

    def _on_audio(self, indata, _frames, _time_info, status):     # noqa: ANN001
        if status:
            self.overflows += 1
        try:
            audio = np.asarray(indata, dtype=np.float32).reshape(-1)
            if audio.size:
                # the raw block, exactly as PortAudio handed it over, before anything is
                # done to it: this is the evidence a fault can be measured on
                self.keep.append(audio.copy())
                room = int(self.keep_seconds * float(self.samplerate or RATE))
                have = sum(len(b) for b in self.keep)
                while self.keep and have - len(self.keep[0]) >= room:
                    have -= len(self.keep.pop(0))
                rms = float(np.sqrt(np.mean(audio * audio)))
                db = 20.0 * np.log10(rms) if rms > 1e-9 else -120.0
                # a meter, not a filter: he has to be able to see whether the machine
                # is hearing anything at all, which no transcript can tell him
                self.level_dbfs = round(max(-120.0, float(db)), 1)
                self.blocks += 1
                # exact zeros are not a quiet room, they are a device that is not
                # delivering: a blocked microphone on Windows opens and returns silence
                # for ever, with no error anywhere
                if float(np.abs(audio).max()) < 1e-7:
                    self.silent_seconds = round(self.silent_seconds
                                                + audio.size / float(self.samplerate or RATE), 2)
                else:
                    self.silent_seconds = 0.0
                    self.locked = True
            if self.samplerate != RATE:
                audio = resample(audio, self.samplerate)
            if self._leftover.size:
                audio = np.concatenate([self._leftover, audio])
            usable = (audio.size // CHUNK) * CHUNK
            self._leftover = audio[usable:]
            for i in range(0, usable, CHUNK):
                for utt in self.endpointer.push(audio[i:i + CHUNK]):
                    try:
                        self.queue.put_nowait(utt)
                    except Exception:                     # noqa: BLE001  a full queue
                        self.dropped += 1
        except Exception as exc:                          # noqa: BLE001
            # never raise out of the callback: PortAudio stops the stream on it, which
            # is the microphone that closes by itself
            self.errors.append(f"callback {type(exc).__name__}: {exc}")

    def _consume(self) -> None:
        import queue

        while not self._stop.is_set() or not self.queue.empty():
            try:
                utt = self.queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.on_utterance(utt)
            except Exception as exc:                          # noqa: BLE001
                self.errors.append(f"handler {type(exc).__name__}: {exc}")

    def stop(self) -> None:
        self._stop.set()
        sup = getattr(self, "_supervisor", None)
        if sup is not None:
            sup.join(timeout=2.0)
            self._supervisor = None
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        finally:
            self._stream = None
        for utt in self.endpointer.flush():
            try:
                self.queue.put_nowait(utt)
            except Exception:                                 # noqa: BLE001
                pass
        if self._worker is not None:
            self._worker.join(timeout=3.0)
            self._worker = None

    @property
    def running(self) -> bool:
        return self._stream is not None

    def problem(self) -> str:
        """What is wrong with the capture, in his language, or "" when nothing is.

        Three answers, and each names the thing he can act on: no device at all, a device
        that delivers nothing (which on Windows is usually the privacy setting), or nothing
        wrong.
        """
        if self.dead or (not self.running and self.last_error):
            line = "مفيش مايك بيوصل منه صوت."
            if self.tried:
                line += " جرّبت: " + " / ".join(self.tried[:3]) + "."
            return line + " جرّب مايك تاني."
        if self.silent_seconds >= 3.0:
            # one short line, and it names the setting he can change
            return ("المايك مفتوح بس مش بيوصل منه صوت. ويندوز ممكن يكون مانع البرنامج: "
                    "الإعدادات > الخصوصية > الميكروفون.")
        if self.overflows >= 20 and self.endpointer.chunks == 0:
            return "المايك بيقطع وهو شغال. جرّب تقفل أي برنامج تاني بيستخدم المايك."
        return ""

    def snapshot_wav(self, path: str = "") -> str:
        """Write the last few seconds of the raw stream, and return where it went."""
        if not self.keep:
            return ""
        # the keep list is already trimmed to keep_seconds by the callback; no second cap,
        # or the file holds two seconds and claims five
        audio = np.concatenate(self.keep)
        if self.samplerate != RATE:
            audio = resample(audio, self.samplerate)
        path = path or os.path.join(_state_dir(), "mic-last-5s.wav")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_wav(audio, path)
            self.last_wav = path
            return path
        except Exception:                                # noqa: BLE001
            return ""

    def health(self) -> dict:
        """What the stream is doing, in numbers the window can show."""
        return {"device": self.device_name, "device_index": self.device_index,
                "devices": [d["name"] for d in self.devices],
                "level_dbfs": self.level_dbfs,
                "silent_seconds": self.silent_seconds, "problem": self.problem(),
                "samplerate": self.samplerate, "tried": list(self.tried),
                "opened_with": dict(getattr(self, "opened_with", {})),
                "wav": self.last_wav,
                "locked": self.locked, "running": self.running,
                "overflows": self.overflows, "dropped": self.dropped,
                "errors": self.errors[-3:], "chunks": self.endpointer.chunks}
