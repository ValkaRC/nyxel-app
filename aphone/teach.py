"""Teaching mode: what the agent did, said out loud in his own dialect.

A run leaves screenshots and a trace. This turns them into a short lesson: one
frame per step, one plain sentence per frame, and, where the machine has an
Arabic voice, that sentence spoken.

The sentence is written here, in Egyptian Arabic, from what actually happened on
the screen. It is not a translation of the model's English reasoning, because the
point of the lesson is to be understood by the person watching it, not to expose
the model's notes.

Voice is optional on purpose: if the machine has no Arabic voice, the video is
made with the sentences on screen and the result says plainly that it is silent.
"""
from __future__ import annotations

from .textutil import rtl_kwargs

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field

W, H = 1280, 720
CAPTION_TOP = 520
BG = (16, 18, 22)
FG = (238, 240, 244)
DIM = (150, 158, 170)
ACCENT = (96, 190, 150)
FONT_AR = "/usr/share/fonts/truetype/noto/NotoKufiArabic-Regular.ttf"
FONT_AR_B = "/usr/share/fonts/truetype/noto/NotoKufiArabic-Bold.ttf"
FONT_LAT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


@dataclass
class LessonStep:
    n: int
    action: str
    label: str
    sentence: str
    screenshot: str = ""
    note: str = ""


@dataclass
class Lesson:
    title: str
    task: str
    steps: list = field(default_factory=list)
    voice: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return {"title": self.title, "task": self.task,
                "steps": [{"n": s.n, "action": s.action, "label": s.label,
                           "sentence": s.sentence, "screenshot": s.screenshot} for s in self.steps],
                "voice": self.voice}


LABEL_AR = {
    "the text field": "خانة الكتابة",
    "the search field": "خانة البحث",
    "the message field": "خانة الرسالة",
    "done: the task is finished": "إن الخطوة خلصت",
}


def clean_label(raw: str, note: str = "") -> str:
    """The name of the thing that was touched, in words a person can read."""
    text = (raw or "").strip()
    if text.lower().startswith(("tap", "type", "key")):
        if '"' in text:
            text = text.split('"')[1] if len(text.split('"')) > 1 else ""
        else:
            text = ""
    if not text and note:
        if '"' in note:
            text = note.split('"')[1]
    text = text.strip()
    return LABEL_AR.get(text.lower(), LABEL_AR.get(text, text))


def _sentence(action: str, label: str, note: str) -> str:
    label = (label or "").strip().strip('"')
    if action == "tap" and label:
        return f"لقيت على الشاشة زرار مكتوب عليه {label}، ودُست عليه."
    if action == "tap":
        return "دُست على مكان على الشاشة اسمه مش مكتوب، شوف الصورة."
    if action == "type":
        return "بعد كده كتبت الكلام اللي انت طلبته في الخانة اللي كانت مفتوحة."
    if action == "key":
        return "دُست على زرار في الكيبورد بدل ما أدور على الزرار بعيني."
    if action == "scroll":
        return "نزّلت الصفحة عشان أشوف باقي الحاجات."
    if action == "done":
        return "شفت الكلام ظهر على الشاشة، فقلت خلصت."
    return "عملت خطوة على الشاشة، وتفاصيلها في الصورة."


def script(trace_path: str, title: str = "") -> Lesson:
    """The lesson for one run: one sentence per step, from what really happened."""
    with open(trace_path, "r", encoding="utf-8") as fh:
        trace = json.load(fh)
    task = trace.get("task") or ""
    steps = []
    for row in trace.get("steps") or []:
        act = row.get("action") or {}
        name = act.get("name") or ""
        label = clean_label(act.get("label") or "", str(row.get("note") or ""))
        steps.append(LessonStep(n=int(row.get("step") or len(steps) + 1), action=name,
                                label=label[:40],
                                sentence=_sentence(name, label, row.get("note", "")),
                                screenshot=row.get("screenshot") or "",
                                note=str(row.get("note") or "")[:80]))
    ok = bool(trace.get("success"))
    head = "الدرس: إزاي عملت اللي طلبته" if ok else "الدرس: إزاي حاولت، وفين وقفت"
    return Lesson(title=title or head, task=task, steps=steps)


_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def _safe(text: str) -> str:
    """What this font can draw: Arabic punctuation and Arabic digits.

    The Arabic faces have no Latin glyphs at all, so an ASCII colon, a slash or a
    digit turns into an empty box. Everything drawn here goes through this first.
    """
    text = (text or "").translate(_AR_DIGITS)
    return (text.replace(":", "،").replace("/", " من ")
                .replace("“", "").replace("”", "")
                .replace("«", "").replace("»", "")
                .replace("(", " ").replace(")", " ")
                .replace(".", "\u06d4").replace("!", "\u06d4"))


# An Arabic face first, then whatever else this machine has. A Windows box has no
# DejaVu and no Noto, so the old two-step fallback raised OSError there and took the
# whole teaching run down. Order matters: a face without Arabic draws empty boxes,
# so Arabic-capable files come first and the bitmap default is the last resort.
_AR_CANDIDATES = [
    FONT_AR,
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/tahoma.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    FONT_LAT,
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
_AR_CANDIDATES_B = [
    FONT_AR_B,
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/tahomabd.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
] + _AR_CANDIDATES[1:]

FONT_STATE = {"path": None, "degraded": False}


def font_state() -> dict:
    """What drew the frames. Degraded means no Arabic face was found on this machine."""
    return dict(FONT_STATE)


def _font(size: int, bold: bool = False, candidates=None):
    from PIL import ImageFont
    cands = list(candidates if candidates is not None else
                 (_AR_CANDIDATES_B if bold else _AR_CANDIDATES))
    for path in cands:
        try:
            font = ImageFont.truetype(path, size)
        except OSError:
            continue
        if not FONT_STATE["path"] or "arial" in path.lower() or "noto" in path.lower() \
                or "tahoma" in path.lower() or "segoe" in path.lower():
            FONT_STATE["path"] = path
            FONT_STATE["degraded"] = "dejavu" in path.lower()
        return font
    FONT_STATE["degraded"] = True
    try:
        return ImageFont.load_default(size)
    except TypeError:                     # Pillow older than 10.1 takes no size
        return ImageFont.load_default()


def _wrap(draw, text: str, font, width: int) -> list[str]:
    words = text.split()
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font, **rtl_kwargs()) <= width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:3]


def frame(lesson: Lesson, step: LessonStep, index: int, path: str) -> str:
    """One picture: the screenshot that was taken, and the sentence said over it."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    title_f, body_f, meta_f = _font(30, True), _font(34), _font(20)

    d.text((W - 40, 34), _safe(lesson.title), font=title_f, fill=FG, anchor="ra", **rtl_kwargs())
    d.text((W - 40, 76), _safe(lesson.task[:70]), font=meta_f, fill=DIM, anchor="ra", **rtl_kwargs())
    d.text((40, 40), _safe(f"{index + 1} / {len(lesson.steps)}"), font=meta_f, fill=ACCENT,
           anchor="la", **rtl_kwargs())

    shot_box = (40, 120, W - 40, CAPTION_TOP - 24)
    if step.screenshot and os.path.exists(step.screenshot):
        shot = Image.open(step.screenshot).convert("RGB")
        sw, sh = shot_box[2] - shot_box[0], shot_box[3] - shot_box[1]
        scale = min(sw / shot.width, sh / shot.height)
        shot = shot.resize((max(1, int(shot.width * scale)), max(1, int(shot.height * scale))))
        x = shot_box[0] + (sw - shot.width) // 2
        y = shot_box[1] + (sh - shot.height) // 2
        img.paste(shot, (x, y))
        d.rectangle([x - 1, y - 1, x + shot.width, y + shot.height], outline=(60, 66, 76))
    else:
        d.rectangle(shot_box, outline=(60, 66, 76))
        d.text(((shot_box[0] + shot_box[2]) // 2, (shot_box[1] + shot_box[3]) // 2),
               "مفيش صورة للخطوة دي", font=body_f, fill=DIM, anchor="mm", **rtl_kwargs())

    lines = _wrap(d, _safe(step.sentence), body_f, W - 120)
    y = CAPTION_TOP + 10
    for line in lines:
        d.text((W - 60, y), line, font=body_f, fill=FG, anchor="ra", **rtl_kwargs())
        y += 52
    img.save(path)
    return path


def frames(lesson: Lesson, out_dir: str) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for i, step in enumerate(lesson.steps):
        paths.append(frame(lesson, step, i, os.path.join(out_dir, f"step-{i + 1:02d}.png")))
    return paths


def narrate(lesson: Lesson, out_dir: str, force: bool = False) -> dict:
    """Speak each sentence with the machine's own voice, if it has an Arabic one."""
    os.makedirs(out_dir, exist_ok=True)
    if os.name != "nt" and not force:
        return {"ok": False, "engine": "", "files": [],
                "reason": "مفيش صوت عربي على الجهاز ده (ويندوز بس فيه SAPI)"}
    files = []
    for i, step in enumerate(lesson.steps):
        wav = os.path.join(out_dir, f"say-{i + 1:02d}.wav")
        ps = ("Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$s.SelectVoiceByHints('NotSet', 'NotSet', 0, [System.Globalization.CultureInfo]::new('ar-EG')); "
              f"$s.SetOutputToWaveFile('{wav}'); $s.Speak('{step.sentence}'); $s.Dispose()")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, timeout=60, shell=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "engine": "sapi", "files": files,
                    "reason": f"الصوت ماشتغلش: {type(exc).__name__}"}
        if os.path.exists(wav):
            files.append(wav)
    if not files:
        return {"ok": False, "engine": "sapi", "files": [], "reason": "مفيش صوت اتولد"}
    return {"ok": True, "engine": "sapi", "files": files, "reason": ""}


def video(frame_paths: list[str], out_mp4: str, seconds: float = 3.6,
          audio: list[str] | None = None) -> dict:
    """Assemble the frames into one file. Silent unless every step has a voice."""
    ffmpeg = shutil.which("ffmpeg") or "/opt/instinct/media/bin/ffmpeg"
    if not frame_paths:
        return {"ok": False, "reason": "مفيش صور أعمل منها فيديو"}
    work = os.path.dirname(out_mp4)
    os.makedirs(work, exist_ok=True)
    listing = os.path.join(work, "frames.txt")
    with open(listing, "w", encoding="utf-8") as fh:
        for p in frame_paths:
            fh.write(f"file '{os.path.abspath(p)}'\n")
            fh.write(f"duration {seconds}\n")
        fh.write(f"file '{os.path.abspath(frame_paths[-1])}'\n")
    argv = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", listing]
    if audio and len(audio) == len(frame_paths):
        alist = os.path.join(work, "audio.txt")
        with open(alist, "w", encoding="utf-8") as fh:
            for p in audio:
                fh.write(f"file '{os.path.abspath(p)}'\n")
        argv += ["-f", "concat", "-safe", "0", "-i", alist, "-shortest"]
    argv += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "25", out_mp4]
    try:
        res = subprocess.run(argv, capture_output=True, timeout=180, shell=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "reason": f"ffmpeg ماشتغلش: {type(exc).__name__}"}
    if res.returncode != 0 or not os.path.exists(out_mp4):
        return {"ok": False, "reason": (res.stderr or b"").decode("utf-8", "replace")[-300:]}
    return {"ok": True, "path": out_mp4, "seconds": round(len(frame_paths) * seconds, 1),
            "narrated": bool(audio and len(audio) == len(frame_paths))}


def make(trace_path: str, out_dir: str) -> dict:
    """Trace in, lesson out: frames, optional voice, one video file."""
    lesson = script(trace_path)
    fdir = os.path.join(out_dir, "frames")
    paths = frames(lesson, fdir)
    voice = narrate(lesson, os.path.join(out_dir, "voice"))
    lesson.voice = voice
    vid = video(paths, os.path.join(out_dir, "lesson.mp4"),
                audio=voice.get("files") if voice.get("ok") else None)
    out = {"lesson": lesson.to_json(), "frames": len(paths), "video": vid,
           "voice": voice, "trace": os.path.basename(trace_path)}
    with open(os.path.join(out_dir, "lesson.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    return out
