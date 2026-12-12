"""Where the microphone's audio comes from.

The shipped path records from the default input. The tests point at a wav file, so
the button can be exercised end to end on a machine with no microphone at all - the
same trick as the injectable dialog search, for the same reason: a path that can
only be walked by hand is a path nobody checks.

A source has one method: record() returns the path of a 16 kHz mono wav.
"""
from __future__ import annotations

import os
import tempfile
import time
import wave

RATE = 16000


class WavSource:
    """A clip that is already on disk. Used by the tests and by the proof on the runner."""

    def __init__(self, path: str):
        self.path = path

    def record(self, seconds: float | None = None) -> str:
        if not os.path.isfile(self.path):
            raise FileNotFoundError(self.path)
        return self.path


class MicSource:
    """The default input, recorded to a wav the client can read."""

    def __init__(self, seconds: float = 4.0, out_dir: str = ""):
        self.seconds = seconds
        self.out_dir = out_dir or os.path.join(tempfile.gettempdir(), "nyxel-clips")

    def record(self, seconds: float | None = None) -> str:
        # no numpy here, on purpose: sounddevice brings it, this module does not need it,
        # and a test job that never installed it died on the import rather than on the
        # recording. The device hands back a buffer; the buffer goes straight to the file.
        import sounddevice as sd

        os.makedirs(self.out_dir, exist_ok=True)
        frames = int(RATE * float(seconds or self.seconds))
        data = sd.rec(frames, samplerate=RATE, channels=1, dtype="int16")
        sd.wait()
        # two presses inside one second are two clips, not one clip written twice
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = os.path.join(self.out_dir, "clip-%s.wav" % stamp)
        n = 1
        while os.path.exists(path):
            n += 1
            path = os.path.join(self.out_dir, "clip-%s-%d.wav" % (stamp, n))
        # the same lift the live path applies: a distant microphone must not be the reason
        # the words are missed, and a loud one is left exactly as it was
        from .live import normalise

        import numpy as np

        samples = normalise(np.frombuffer(memoryview(data), dtype=np.int16)
                            .astype(np.float32) / 32768.0)
        with wave.open(path, "wb") as fh:
            fh.setnchannels(1)
            fh.setsampwidth(2)
            fh.setframerate(RATE)
            fh.writeframes((samples * 32767.0).astype("int16").tobytes())
        return path


def default_source(seconds: float = 4.0, out_dir: str = "") -> MicSource:
    return MicSource(seconds=seconds, out_dir=out_dir)
