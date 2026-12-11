"""Things the machine does itself, with no window and no program to launch.

Screenshot, lock, volume up, volume down. Each one is a single call on Windows, and each
one refuses in words on a machine that cannot do it, rather than pretending and leaving the
user to wonder.

Two rules that come from the product side, not from the platform:

* a screenshot is saved where a person looks for it, under a name they can read, and the
  answer says the path out loud. A screenshot the user cannot find is a failed screenshot.
* locking is the most destructive of the four, so it must not fire on a near-miss: the
  sentence has to name the computer or the screen. "اقفل المفكرة" closes Notepad; it never
  locks the machine, and a test says so.
"""
from __future__ import annotations

import os
from datetime import datetime

SCREENSHOT = "screenshot"
LOCK = "lock"
VOLUME_UP = "volume_up"
VOLUME_DOWN = "volume_down"

# The words that mean each of these. Written the way they are said, folded the same way the
# rest of the program folds Arabic, and deliberately narrow for lock.
PHRASES: dict[str, list[str]] = {
    SCREENSHOT: ["صوره الشاشه", "صور الشاشه", "صورة الشاشة", "لقطه الشاشه", "لقطة الشاشة",
                 "لقطه من الشاشه", "خد لقطه", "اعمل لقطه", "screenshot", "screen shot",
                 "screenshot of the screen", "capture the screen", "grab the screen"],
    LOCK: ["اقفل الكمبيوتر", "اقفل الجهاز", "اقفل الشاشه", "قفل الكمبيوتر", "قفل الجهاز",
           "قفل الشاشه", "اقفل اللاب", "lock the computer", "lock computer", "lock the screen",
           "lock screen", "lock the pc", "lock"],
    VOLUME_UP: ["علي الصوت", "ارفع الصوت", "زود الصوت", "علي صوت", "volume up", "turn it up",
                "louder", "increase the volume"],
    VOLUME_DOWN: ["وطي الصوت", "قلل الصوت", "اخفض الصوت", "وطي صوت", "volume down",
                  "turn it down", "quieter", "decrease the volume"],
}

# "متقفلش"، "من غير ما تقفل": a negation anywhere before the verb means do not.
NEGATIONS = ["من غير", "بلاش", "مت", "ما تقفل", "مش عايز", "لا ", "don't", "do not", "dont"]


def _fold(text: str) -> str:
    from .match import normalize_label
    return normalize_label(text or "")


def read_system(task: str) -> str:
    """Which of the four this sentence asks for, or "" when it asks for none of them."""
    folded = _fold(task)
    if not folded:
        return ""
    for intent, phrases in PHRASES.items():
        for phrase in phrases:
            needle = _fold(phrase)
            if needle and needle in folded:
                return intent
    return ""


def negated(task: str) -> bool:
    folded = _fold(task)
    return any(_fold(n).strip() and _fold(n).strip() in folded for n in NEGATIONS)


def pictures_dir(root: str = "") -> str:
    """Where a person looks for their pictures on this machine."""
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    for name in ("Pictures", "My Pictures"):
        candidate = os.path.join(home, name)
        if os.path.isdir(candidate):
            return candidate
    if os.name == "nt" and home and os.path.isdir(home):
        candidate = os.path.join(home, "Pictures")
        try:
            os.makedirs(candidate, exist_ok=True)
            return candidate
        except OSError:
            pass
    if root:
        candidate = os.path.join(root, "Pictures")
        try:
            os.makedirs(candidate, exist_ok=True)
            return candidate
        except OSError:
            pass
    return ""


def screenshot_name(when: datetime | None = None) -> str:
    stamp = (when or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"nyxel-screenshot-{stamp}.png"


def screenshot(path: str = "", root: str = "", grab=None) -> dict:
    """Grab the screen, save it where it can be found, and say where."""
    folder = os.path.dirname(path) if path else pictures_dir(root)
    if not folder:
        return {"ok": False, "why": "مفيش مجلد صور أحفظ فيه"}
    target = path or os.path.join(folder, screenshot_name())
    if os.path.exists(target):
        base, ext = os.path.splitext(target)
        n = 2
        while os.path.exists(f"{base}-{n}{ext}"):
            n += 1
        target = f"{base}-{n}{ext}"
    try:
        if grab is None:
            from PIL import ImageGrab
            grab = ImageGrab.grab
        img = grab()
        os.makedirs(folder, exist_ok=True)
        img.save(target)
    except Exception as exc:
        return {"ok": False, "why": f"مقدرتش أصور الشاشة: {type(exc).__name__}: {exc}"}
    return {"ok": True, "saved": target, "why": f"حفظت الصورة في {target}"}


def lock(locker=None) -> dict:
    """Lock the machine. Refuses off Windows instead of doing something else."""
    if locker is None:
        if os.name != "nt":
            return {"ok": False, "why": "قفل الجهاز محتاج ويندوز"}
        try:
            import ctypes
            locker = ctypes.windll.user32.LockWorkStation
        except Exception as exc:
            return {"ok": False, "why": f"مقدرتش أوصل لقفل الجهاز: {exc}"}
    try:
        locker()
    except Exception as exc:
        return {"ok": False, "why": f"القفل ماشتغلش: {type(exc).__name__}: {exc}"}
    return {"ok": True, "why": "قفلت الجهاز"}


def _key_event(code: int, press=None) -> dict:
    try:
        if press is None:
            if os.name != "nt":
                return {"ok": False, "why": "الصوت محتاج ويندوز"}
            import ctypes
            user32 = ctypes.windll.user32
            press = lambda c: (user32.keybd_event(c, 0, 0, 0),          # noqa: E731
                               user32.keybd_event(c, 0, 2, 0))
        press(code)
    except Exception as exc:
        return {"ok": False, "why": f"الصوت ماشتغلش: {type(exc).__name__}: {exc}"}
    return {"ok": True}


VK_VOLUME_UP = 0xAF
VK_VOLUME_DOWN = 0xAE


def volume(direction: int, press=None) -> dict:
    """One step up or down, as the keyboard's own volume keys do it."""
    if direction not in (1, -1):
        return {"ok": False, "why": "اتجاه الصوت مش معروف"}
    out = _key_event(VK_VOLUME_UP if direction > 0 else VK_VOLUME_DOWN, press=press)
    if out.get("ok"):
        out["why"] = "علّيت الصوت" if direction > 0 else "وطّيت الصوت"
    return out


def run(intent: str, root: str = "", **kwargs) -> dict:
    """Run one of the four by its name."""
    if intent == SCREENSHOT:
        return screenshot(root=root, **kwargs)
    if intent == LOCK:
        return lock(**kwargs)
    if intent == VOLUME_UP:
        return volume(1, **kwargs)
    if intent == VOLUME_DOWN:
        return volume(-1, **kwargs)
    return {"ok": False, "why": f"مش عارف أعمل {intent}"}
