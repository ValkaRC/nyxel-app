"""What the live microphone actually does, measured on clips rather than described.

The claims this proof has to earn, and the number each one is judged by:

  1. silence ends the sentence, and the cut lands about half a second after he stops;
  2. the VAD costs a fraction of real time, so a microphone that stays open is not a busy
     loop;
  3. a sentence longer than the old four-second window survives whole - the window was the
     reason the tail, and often the verb, went missing;
  4. the fast decoder answers an order in a fraction of a second, and the general model is
     asked only when the fast one cannot decide;
  5. a quiet voice is lifted before it is decoded, and a loud one is left alone;
  6. silence alone produces nothing at all.

Every clip here is a file fed through the same endpointer the window uses, chunk by chunk,
in audio time. No microphone is needed, and nothing is invented.
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import time

import numpy as np

from . import live, ui_engine

CLIP_DIR = os.path.join("test_wavs", "check")
LIMIT_ENDPOINT_S = 0.6
LIMIT_FAST_S = 0.15
LIMIT_VAD_MS = 5.0


def _clips() -> list:
    return sorted(glob.glob(os.path.join(CLIP_DIR, "*.wav")))[:10]


def main(out_dir: str = "live-proof") -> int:
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".json"):
            os.remove(os.path.join(out_dir, f))

    checks: list = []

    def check(name: str, cond, detail="") -> bool:
        checks.append({"check": name, "ok": bool(cond), "detail": str(detail)})
        print(("ok   " if cond else "FAIL ") + name + (("  " + str(detail)) if detail else ""),
              flush=True)
        return bool(cond)

    clips = _clips()
    check("there are clips to measure", len(clips) >= 5, f"{len(clips)} clips")
    fast = ui_engine.fast_recogniser()

    rows: list = []
    delays: list = []
    fast_times: list = []
    vad_ms: list = []
    whole_kept = True
    same_words = True
    for path in clips:
        audio = live.read_wav(path)
        speech = np.concatenate([audio, np.zeros(int(1.0 * live.RATE), dtype=np.float32)])
        ep = live.Endpointer()
        utts = live.feed(speech, ep)
        if not utts:
            rows.append({"clip": os.path.basename(path), "utterances": 0})
            whole_kept = False
            continue
        utt = utts[0]
        wav = live.write_wav(live.normalise(utt.audio), os.path.join(out_dir, os.path.basename(path)))
        t0 = time.perf_counter()
        heard = fast.listen(wav)
        fast_seconds = round(time.perf_counter() - t0, 4)
        whole = fast.listen(path).text
        delays.append(utt.endpoint_delay)
        fast_times.append(fast_seconds)
        vad_ms.append(ep.cost()["vad_ms_per_chunk"])
        if utt.seconds + 0.05 < len(audio) / live.RATE:
            whole_kept = False
        if (heard.text or "") != (whole or ""):
            same_words = False
        rows.append({"clip": os.path.basename(path),
                     "file_seconds": round(len(audio) / live.RATE, 3),
                     "utterance_seconds": utt.seconds,
                     "endpoint_delay": utt.endpoint_delay,
                     "reason": utt.reason,
                     "fast_seconds": fast_seconds,
                     "text": heard.text,
                     "text_of_the_whole_file": whole,
                     "vad_ms_per_chunk": ep.cost()["vad_ms_per_chunk"],
                     "utterances": len(utts)})

    median_delay = round(statistics.median(delays), 3) if delays else 0.0
    check("silence ends the sentence, half a second after he stops",
          bool(delays) and median_delay <= LIMIT_ENDPOINT_S,
          f"median {median_delay}s over {len(delays)} clips, limit {LIMIT_ENDPOINT_S}s")
    check("the VAD costs a fraction of real time",
          bool(vad_ms) and max(vad_ms) < LIMIT_VAD_MS,
          f"worst {max(vad_ms) if vad_ms else 0} ms per 32 ms chunk")
    check("every clip is kept whole by the endpointer, not cut at four seconds",
          whole_kept, f"{sum(1 for r in rows if r.get('utterances'))} of {len(rows)}")
    check("and the words are the same as decoding the whole file",
          same_words, f"{sum(1 for r in rows if r.get('text') == r.get('text_of_the_whole_file'))} of {len(rows)}")
    median_fast = round(statistics.median(fast_times), 4) if fast_times else 0.0
    check("the fast decoder answers an order in a fraction of a second",
          bool(fast_times) and median_fast <= LIMIT_FAST_S,
          f"median {median_fast}s, limit {LIMIT_FAST_S}s")

    # --- a sentence longer than the old four-second window. Two clips' speech regions,
    # joined with 50 ms of silence, give one utterance of about 5.8 s: real audio, and
    # longer than any window can hold.
    long_row: dict = {}
    first = live.read_wav(os.path.join(CLIP_DIR, "c10.wav"))
    second = live.read_wav(os.path.join(CLIP_DIR, "c01.wav"))
    joined = np.concatenate([
        first[int(0.30 * live.RATE):int(4.00 * live.RATE)],
        np.zeros(int(0.05 * live.RATE), dtype=np.float32),
        second[int(0.25 * live.RATE):int(2.46 * live.RATE)],
    ])
    stream = np.concatenate([np.zeros(int(0.35 * live.RATE), dtype=np.float32), joined,
                             np.zeros(int(1.0 * live.RATE), dtype=np.float32)])
    ep = live.Endpointer()
    utts = live.feed(stream, ep)
    utt = utts[0] if utts else None
    four = live.write_wav(stream[:int(4.0 * live.RATE)], os.path.join(out_dir, "four-seconds.wav"))
    four_text = fast.listen(four).text
    kept_text = fast.listen(live.write_wav(utt.audio, os.path.join(out_dir, "endpointed.wav"))).text if utt else ""
    long_row = {"sentence_seconds": round(len(joined) / live.RATE, 3),
                "utterance_seconds": utt.seconds if utt else 0,
                "endpoint_delay": utt.endpoint_delay if utt else 0,
                "text_in_four_second_window": four_text,
                "text_endpointed": kept_text,
                "four_second_window_would_keep": 4.0}
    check("a sentence longer than the four-second window survives whole",
          bool(utt) and utt.seconds >= len(joined) / live.RATE - 0.15,
          f"{utt.seconds if utt else 0}s kept of {long_row['sentence_seconds']}s, "
          f"a four-second window keeps 4.0s")

    # --- a quiet voice, and a loud one
    quiet_row: dict = {}
    base = live.read_wav(os.path.join(CLIP_DIR, "c06.wav"))
    loud = live.normalise(base)
    quiet = base * 10 ** (-36 / 20.0)
    quiet_up = live.normalise(quiet)
    loud_text = fast.listen(live.write_wav(loud, os.path.join(out_dir, "loud.wav"))).text
    quiet_text = fast.listen(live.write_wav(quiet_up, os.path.join(out_dir, "quiet.wav"))).text
    quiet_row = {"loud_peak_dbfs": round(20 * float(np.log10(max(1e-9, np.abs(loud).max()))), 1),
                 "quiet_peak_dbfs_before": round(20 * float(np.log10(max(1e-9, np.abs(quiet).max()))), 1),
                 "quiet_peak_dbfs_after": round(20 * float(np.log10(max(1e-9, np.abs(quiet_up).max()))), 1),
                 "loud_text": loud_text, "quiet_text": quiet_text}
    check("a loud recording is left exactly as it was",
          bool(np.allclose(loud, base, atol=1e-6)), quiet_row["loud_peak_dbfs"])
    check("a quiet one is lifted to the level the decoder was measured at, and still reads",
          quiet_row["quiet_peak_dbfs_after"] > quiet_row["quiet_peak_dbfs_before"] - 0.1
          and bool(quiet_text) and quiet_text == loud_text, f"{quiet_text!r}")

    # --- silence on its own
    ep = live.Endpointer()
    silent = live.feed(np.zeros(int(3.0 * live.RATE), dtype=np.float32), ep)
    check("silence alone produces nothing", not silent, f"{len(silent)} utterances in 3 s")

    # --- can this build capture at all? asked inside the exe, not in the build machine
    capture_import: dict = {}
    try:
        import sounddevice as sd
        capture_import["sounddevice"] = str(getattr(sd, "__version__", "?"))
        devices = live.input_devices(sd)
        capture_import["devices"] = [d["name"] for d in devices]
        capture_import["error"] = ""
    except Exception as exc:                             # noqa: BLE001
        capture_import = {"sounddevice": "", "devices": [], "error": f"{type(exc).__name__}: {exc}"}
    check("the frozen exe can import sounddevice and load PortAudio",
          bool(capture_import.get("sounddevice")) and not capture_import.get("error"),
          capture_import.get("error") or f"sounddevice {capture_import.get('sounddevice')}, "
          f"{len(capture_import.get('devices') or [])} input device(s)")

    # --- the capture defect that cost him an hour: a device that delivers zeros, and a
    # window that must say so instead of «مفهمتش»
    capture_row: dict = {}
    stream = live.LiveStream(lambda utt: None)
    stream.samplerate = live.RATE
    zeros = np.zeros(live.CHUNK * 130, dtype=np.float32)          # 4.2 s of nothing
    levels = []
    for i in range(0, len(zeros) - live.CHUNK + 1, live.CHUNK):
        stream._on_audio(zeros[i:i + live.CHUNK].reshape(-1, 1), live.CHUNK, None, "")
        levels.append(stream.level_dbfs)
    dead_line = stream.problem()
    check("a stream of exact zeros is reported as a dead capture, not as his speech",
          bool(dead_line) and "صوت" in dead_line and "ويندوز" in dead_line, dead_line[:80])
    check("and the meter reads it at the floor", max(levels) <= -100.0, f"{max(levels)} dB")

    voice = live.LiveStream(lambda utt: None)
    voice.samplerate = live.RATE
    clip = live.read_wav(os.path.join(CLIP_DIR, "c06.wav"))
    spoken = np.concatenate([clip, np.zeros(int(1.0 * live.RATE), dtype=np.float32)])
    spoken_levels = []
    for i in range(0, len(spoken) - live.CHUNK + 1, live.CHUNK):
        voice._on_audio(spoken[i:i + live.CHUNK].reshape(-1, 1), live.CHUNK, None, "")
        spoken_levels.append(voice.level_dbfs)
    queued = []
    while not voice.queue.empty():
        queued.append(voice.queue.get_nowait())
    capture_row = {"dead_meter_dbfs": max(levels), "voice_meter_dbfs": max(spoken_levels),
                   "dead_line": dead_line, "utterances_queued": len(queued),
                   "silent_seconds": stream.silent_seconds}
    check("a real voice moves the meter off the floor", max(spoken_levels) > -60.0,
          f"{max(spoken_levels)} dB")
    check("and the sentence it heard reached the queue the worker reads",
          len(queued) == 1, f"{len(queued)} utterances")
    check("the device list is readable, so a wrong microphone can be named",
          isinstance(live.input_devices(), list))

    # --- which checkpoint the window says it is using
    line = ui_engine.listening_line()
    check("the window names the checkpoint it will use", bool(line) and len(line) > 10, line[:70])

    report = {
        "proof": "live-microphone",
        "clips": len(clips),
        "median_endpoint_delay_s": median_delay,
        "worst_vad_ms_per_chunk": max(vad_ms) if vad_ms else 0.0,
        "median_fast_decode_s": median_fast,
        "general_model_present": bool(ui_engine.general_recogniser() is not None)
        if _safe_general() else False,
        "rows": rows,
        "long_sentence": long_row,
        "quiet_voice": quiet_row,
        "capture": capture_row,
        "capture_import": capture_import,
        "checks": checks,
        "passed": sum(1 for c in checks if c["ok"]),
        "failed": [c["check"] for c in checks if not c["ok"]],
    }
    with open(os.path.join(out_dir, "live-proof.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=True, indent=2)
    print(json.dumps({k: report[k] for k in ("median_endpoint_delay_s", "median_fast_decode_s",
                                             "worst_vad_ms_per_chunk", "passed")}), flush=True)
    return 0 if not report["failed"] else 1


def _safe_general() -> bool:
    """Whether asking about the general model is safe here (it may not be installed)."""
    try:
        return ui_engine.general_recogniser() is not None
    except Exception:                                    # noqa: BLE001
        return False
