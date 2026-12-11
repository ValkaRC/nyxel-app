"""The microphone itself: frames in, whole sentences out.

`listen.py` decides where a sentence starts and ends. This module is the part
that gets the sound: a real input device when the machine has one, a WAV file
when it does not (tests, and the lab, which has no microphone).

The rule kept here: nothing above this module knows whether the sound came from
a device or a file. If the microphone path and the file path ever disagree, the
tests here fail.
"""
from __future__ import annotations

import os
import wave
from dataclasses import dataclass, field

from .listen import FRAME_MS, SAMPLE_RATE, Listener, Utterance


class MicUnavailable(RuntimeError):
    pass


@dataclass
class SessionResult:
    utterances: list[Utterance] = field(default_factory=list)
    frames: int = 0
    seconds: float = 0.0
    closed_by: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.utterances)


def frames_from_wav(path: str, frame_ms: int = FRAME_MS) -> list[bytes]:
    """A WAV as 20 ms frames of 16-bit mono at the rate the VAD expects."""
    with wave.open(path, "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise MicUnavailable("the wav must be mono, 16-bit")
        rate = wf.getframerate()
        data = wf.readframes(wf.getnframes())
    if rate != SAMPLE_RATE:
        raise MicUnavailable(f"the wav is {rate} Hz; the VAD works at {SAMPLE_RATE} Hz")
    size = int(SAMPLE_RATE * frame_ms / 1000) * 2
    return [data[i:i + size] for i in range(0, len(data), size)]


def run_frames(listener: Listener, frames, clock=None) -> SessionResult:
    """Feed frames to a listener and collect the sentences it closes.

    `clock` makes the timings deterministic in tests; the device path passes
    `time.monotonic`, so the number reported is real wall time.
    """
    import time
    clock = clock or time.monotonic
    res = SessionResult()
    t0 = clock()
    step = FRAME_MS / 1000.0
    t = 0.0
    for f in frames:
        t += step
        got = listener.feed(f, t=t)
        res.frames += 1
        if got is not None:
            res.utterances.append(got)
            res.closed_by.append(got.reason)
    if listener.open:
        tail = listener.release(t=t)
        if tail is not None:
            res.utterances.append(tail)
            res.closed_by.append(tail.reason)
    res.seconds = round(clock() - t0, 3)
    return res


def device_available() -> tuple[bool, str]:
    """Is there a real microphone this program can open, and how would it open it."""
    try:
        import sounddevice as sd  # noqa: F401
    except Exception as exc:
        return False, (f"sounddevice not installed ({exc}). It is in requirements.txt; "
                       "the packaged build bundles it.")
    try:
        import sounddevice as sd
        devices = [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
    except Exception as exc:
        return False, f"no audio device could be queried: {exc}"
    if not devices:
        return False, "no input device is connected"
    return True, f"{len(devices)} input device(s), default: {sd.query_devices(kind='input')['name']}"


def run_device(listener: Listener, seconds: float = 8.0, on_utterance=None) -> SessionResult:
    """Listen to the real microphone for `seconds`. Needs a device and sounddevice."""
    ok, why = device_available()
    if not ok:
        raise MicUnavailable(why)
    import queue

    import sounddevice as sd

    q: queue.Queue = queue.Queue()

    def callback(indata, frames, time_info, status):
        q.put(bytes(indata))

    res = SessionResult()
    block = int(SAMPLE_RATE * FRAME_MS / 1000)
    import time
    t0 = time.monotonic()
    with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=block, dtype="int16",
                           channels=1, callback=callback):
        while time.monotonic() - t0 < seconds:
            try:
                pcm = q.get(timeout=0.5)
            except queue.Empty:
                continue
            t = time.monotonic() - t0
            got = listener.feed(pcm, t=t)
            res.frames += 1
            if got is not None:
                res.utterances.append(got)
                res.closed_by.append(got.reason)
                if on_utterance is not None:
                    on_utterance(got)
    if listener.open:
        tail = listener.release()
        if tail is not None:
            res.utterances.append(tail)
            res.closed_by.append(tail.reason)
    res.seconds = round(time.monotonic() - t0, 3)
    return res


def listen_once(seconds: float = 8.0, mode: str = "ptt", wake: str = "", frames=None) -> dict:
    """One microphone session, reported as plain data (used by the CLI and tests).

    Returns the sentences, their timings and - when a speech model is installed -
    the transcript and the time it took. Never raises for a missing model: that
    stage is reported as missing, not as zero.
    """
    from .listen import Listener as _L
    from .voice import Transcriber

    listener = _L(mode=mode, wake=wake)
    if mode == "ptt":
        listener.press()
    out: dict = {"mode": mode, "sentences": [], "mic": device_available()[1]}
    if frames is not None:
        # the same session, fed from a file: one code path for device and file
        res = run_frames(listener, frames)
        out["mic"] = "file"
    else:
        res = run_device(listener, seconds=seconds)
    tr = Transcriber()
    for utt in res.utterances:
        item = {"seconds": utt.seconds, "closed_by": utt.reason, "peak": round(utt.peak, 1)}
        import tempfile
        folder = os.path.join(tempfile.gettempdir(), "aphone-mic")
        item["wav"] = utt.save(folder)
        if tr.available:
            import time
            t0 = time.perf_counter()
            item["transcript"] = tr.transcribe(item["wav"])
            item["transcribe_ms"] = round((time.perf_counter() - t0) * 1000)
        else:
            item["transcript"] = ""
            item["transcribe_error"] = tr.error
        out["sentences"].append(item)
    out["count"] = len(out["sentences"])
    return out
