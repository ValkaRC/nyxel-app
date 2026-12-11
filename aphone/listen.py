"""The microphone belongs to the program, not to a folder of recordings.

What this module is: the front of the voice path. It decides when the user
started talking and when the sentence ended, so the rest of the program gets one
complete utterance instead of a file the user had to prepare.

Three ways in, in the order they are trusted:

* **push to talk** — the default. Press, speak, release. No false starts, and it
  is the one the user asked for first.
* **voice activity** — while the button is held, the end of the sentence is found
  by listening to the sound, not by a timer, with a hard cap so a noisy room
  cannot hold it open forever.
* **always listening** — off by default, opt-in, and it must show that it is on.
  A wake phrase is checked on the transcript, so a television cannot trigger it
  by sounding vaguely like a word.

Nothing is written to disk unless a save folder is given. Nothing leaves the
machine. If the program is speaking and the user starts talking, `barge_in()`
stops the speaking and hands the microphone over.
"""
from __future__ import annotations

import audioop
import os
import time
import wave
from dataclasses import dataclass, field

SAMPLE_RATE = 16_000
FRAME_MS = 20
FRAME_BYTES = int(SAMPLE_RATE * FRAME_MS / 1000) * 2      # 16-bit mono
MIN_SPEECH_MS = 120
HANGOVER_MS = 650          # silence that closes a sentence
HARD_CAP_MS = 15_000
WAKE_PHRASES = ("يا آفون", "آفون", "يا فون")


def level(pcm: bytes) -> float:
    """How loud this frame is, 0..32767. Silence is not an error."""
    if not pcm:
        return 0.0
    try:
        return float(audioop.rms(pcm, 2))
    except audioop.error:
        return 0.0


@dataclass
class Utterance:
    pcm: bytes
    started_at: float
    ended_at: float
    reason: str = "silence"        # silence / cap / release
    peak: float = 0.0

    @property
    def seconds(self) -> float:
        return round(self.ended_at - self.started_at, 3)

    def save(self, folder: str, name: str = "") -> str:
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name or f"utterance-{int(self.started_at)}.wav")
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(self.pcm)
        return path


class Vad:
    """Finds the start and the end of a sentence from the sound itself.

    The noise floor is learned, not fixed: a room with a fan is not a room with a
    person talking, and the same threshold cannot serve both.
    """

    def __init__(self, ratio: float = 3.0, floor: float = 60.0,
                 min_speech_ms: int = MIN_SPEECH_MS, hangover_ms: int = HANGOVER_MS,
                 hard_cap_ms: int = HARD_CAP_MS, frame_ms: int = FRAME_MS):
        self.ratio = ratio
        self.floor = floor
        self.min_speech_ms = min_speech_ms
        self.hangover_ms = hangover_ms
        self.hard_cap_ms = hard_cap_ms
        self.frame_ms = frame_ms
        self.in_speech = False
        self._speech_ms = 0
        self._quiet_ms = 0
        self._open_ms = 0

    def _loud(self, pcm: bytes) -> bool:
        lv = level(pcm)
        loud = lv > max(self.floor * self.ratio, self.floor + 40)
        if not loud:
            # learn the room only while it is quiet
            self.floor = 0.98 * self.floor + 0.02 * max(lv, 1.0)
        return loud

    def reset(self) -> None:
        self.in_speech = False
        self._speech_ms = 0
        self._quiet_ms = 0
        self._open_ms = 0

    def push(self, pcm: bytes) -> str:
        """One frame in. Says 'start', 'end', 'cap' or '' — nothing to report."""
        loud = self._loud(pcm)
        if not self.in_speech:
            if loud:
                self._speech_ms += self.frame_ms
                if self._speech_ms >= self.min_speech_ms:
                    self.in_speech = True
                    self._open_ms = 0
                    self._quiet_ms = 0
                    return "start"
            else:
                self._speech_ms = 0
            return ""
        self._open_ms += self.frame_ms
        self._quiet_ms = 0 if loud else self._quiet_ms + self.frame_ms
        if self._quiet_ms >= self.hangover_ms:
            return "end"
        if self._open_ms >= self.hard_cap_ms:
            return "cap"
        return ""


class Listener:
    """Feeds frames in, hands whole utterances out.

    `mode="ptt"` only listens while the button is held. `mode="auto"` listens
    always, which is what a wake word needs and what must be visible on screen.
    """

    def __init__(self, mode: str = "ptt", vad: Vad | None = None,
                 save_dir: str = "", wake: str = "", clock=time.monotonic):
        if mode not in ("ptt", "auto"):
            raise ValueError("mode is 'ptt' or 'auto'")
        self.mode = mode
        self.vad = vad or Vad()
        self.save_dir = save_dir
        self.wake = wake.strip()
        self.clock = clock
        self._buf: list[bytes] = []
        self._preroll: list[bytes] = []      # the frames just before speech began
        self._preroll_max = max(1, 300 // FRAME_MS)
        self._started = 0.0
        self._peak = 0.0
        self._pressed = False
        self.utterances = 0
        self.last: Utterance | None = None

    # ------------------------------------------------------------------ state
    @property
    def listening(self) -> bool:
        """For the on-screen indicator. Never guess this in the UI."""
        return self._pressed or (self.mode == "auto" and self.vad.in_speech)

    @property
    def open(self) -> bool:
        return bool(self._buf)

    # ------------------------------------------------------------------ input
    def press(self, t: float | None = None) -> None:
        self._pressed = True
        self.vad.reset()
        self._buf = []
        self._preroll = []
        self._started = self.clock() if t is None else t
        self._peak = 0.0

    def release(self, t: float | None = None) -> Utterance | None:
        self._pressed = False
        if not self._buf:
            self.vad.reset()
            return None
        return self._close("release", t)

    def feed(self, pcm: bytes, t: float | None = None) -> Utterance | None:
        """One frame. Returns an utterance only on the frame that closes one."""
        if self.mode == "ptt" and not self._pressed:
            return None
        now = self.clock() if t is None else t
        if self.mode == "ptt":
            # the button is the decision: keep every frame while it is held, and
            # use the VAD only to know when a long press has finished a sentence
            if not self.open:
                self._started = now
                self._peak = 0.0
            self._buf.append(pcm)
            self._peak = max(self._peak, level(pcm))
            event = self.vad.push(pcm)
            if event == "cap":
                return self._close("cap", now)
            return None
        event = self.vad.push(pcm)
        if event == "start":
            # the first syllable is not lost: the frames just before it come too
            self._started = now
            self._peak = 0.0
            self._buf = list(self._preroll)
            self._preroll = []
        if self.open:
            self._buf.append(pcm)
            self._peak = max(self._peak, level(pcm))
        else:
            self._preroll.append(pcm)
            if len(self._preroll) > self._preroll_max:
                self._preroll = self._preroll[-self._preroll_max:]
        if event in ("end", "cap"):
            return self._close("silence" if event == "end" else "cap", now)
        return None

    def _close(self, reason: str, t: float | None = None) -> Utterance:
        now = self.clock() if t is None else t
        utt = Utterance(pcm=b"".join(self._buf), started_at=self._started, ended_at=now,
                        reason=reason, peak=self._peak)
        self._buf = []
        self.vad.reset()
        self.utterances += 1
        self.last = utt
        if self.save_dir and utt.pcm:
            utt.save(self.save_dir)
        return utt


def wake_heard(transcript: str, phrase: str = "") -> tuple[bool, str]:
    """Did the sentence start with a wake phrase? Returns the sentence without it.

    Off unless a phrase is given: always-listening is opt-in, and so is the word.
    """
    text = (transcript or "").strip()
    if not phrase:
        return False, text
    for word in [phrase] + [w for w in WAKE_PHRASES if w != phrase]:
        if text.startswith(word):
            return True, text[len(word):].strip(" ،,.؟!")
    return False, text


class BargeIn:
    """The user talks over the program: it stops talking and listens instead."""

    def __init__(self, ratio: float = 3.0, frames: int = 5, floor: float = 60.0):
        self.ratio = ratio
        self.frames = frames
        self.floor = floor
        self._loud = 0

    def feed(self, pcm: bytes) -> bool:
        if level(pcm) > max(self.floor * self.ratio, self.floor + 40):
            self._loud += 1
        else:
            self._loud = 0
        return self._loud >= self.frames

    def reset(self) -> None:
        self._loud = 0
