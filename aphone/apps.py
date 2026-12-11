"""Command first, screen second.

Some of what the user asks for does not need a screen at all. Writing a note,
opening a program, finding a file: the machine has a real, deterministic way to
do each of those, and driving a window through the accessibility tree to
accomplish the same thing is slower, flakier and harder to test.

So before the agent reads a screen it asks this registry: does the target have a
command that does the job? If yes, it runs that. If the registry is not sure, or
the app has no command for this meaning, the answer is "screen", and the existing
path runs unchanged.

Rules kept here:

* nothing is built with a shell. Every command is a program and a list of
  arguments, so a file name can never turn into a second command;
* only the programs in the table can be started, and only with the intents the
  table lists;
* a file is never overwritten, and a folder is never written into without being
  asked for;
* every decision says why, in Arabic, so the log and the plan preview can show it.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field, field

from . import intent as intent_mod
from .match import normalize_label

# Extensions we will treat as "a file the user named".
FILE_RE = re.compile(r"[\w\u0600-\u06FF][\w\u0600-\u06FF .\-]{0,60}\.(txt|docx?|pdf|xlsx?|csv|png|jpe?g|mp4|mp3|zip)\b",
                     re.IGNORECASE)
PATH_RE = re.compile(r"([A-Za-z]:\\[^\"<>|]+|/[^\s\"<>|]+)")


@dataclass
class AppEntry:
    key: str
    name_ar: str
    program: str                       # executable, resolved by the OS
    detect: tuple = ()                 # window class / process hints
    intents: tuple = ()                # meanings this app can answer by command
    notes: str = ""

    def to_json(self) -> dict:
        return {"key": self.key, "name_ar": self.name_ar, "program": self.program,
                "intents": list(self.intents), "notes": self.notes}


@dataclass
class Command:
    program: str
    args: list
    intent: str
    why: str
    writes: str = ""                   # a path this command will create, if any

    def to_json(self) -> dict:
        return {"program": self.program, "args": list(self.args), "intent": self.intent,
                "why": self.why, "writes": self.writes}


@dataclass
class Resolution:
    kind: str                          # "command", "screen", "choose", "system" or "none"
    command: Command | None = None
    system: str = ""                   # which of the machine's own actions, when kind is "system"
    options: list = field(default_factory=list)
    app: AppEntry | None = None
    why: str = ""
    steps_saved: int = 0

    @property
    def by_command(self) -> bool:
        return self.kind == "command"


# The registry. Small on purpose: each row is something we can test offline.
REGISTRY: list[AppEntry] = [
    AppEntry(key="notepad", name_ar="المفكرة", program="notepad.exe",
             detect=("notepad", "Notepad"), intents=("write", "open"),
             notes="الكتابة في المفكرة بتتحفظ في ملف على طول، مش محتاجة نافذة"),
    AppEntry(key="explorer", name_ar="مستكشف الملفات", program="explorer.exe",
             detect=("explorer", "CabinetWClass"), intents=("open", "find"),
             notes="فتح مجلد أو ملف بمساره"),
    AppEntry(key="calc", name_ar="الآلة الحاسبة", program="calc.exe",
             detect=("calc", "ApplicationFrameWindow"), intents=("open",),
             notes="فتح البرنامج بس، الحساب نفسه على الشاشة"),
    AppEntry(key="browser", name_ar="المتصفح", program="msedge.exe",
             detect=("chrome", "msedge", "MozillaWindowClass"), intents=("open",),
             notes="فتح لينك أو صفحة"),
]


def apps() -> list[dict]:
    return [a.to_json() for a in REGISTRY]


def find_app(hint: str) -> AppEntry | None:
    """Which registered app the words point at, if any."""
    h = normalize_label(hint)
    for app in REGISTRY:
        if h and (app.key in h or normalize_label(app.name_ar) in h):
            return app
    return None


# Window classes several unrelated programs share. On these, the process name
# decides, because the class alone would claim the wrong app (VS Code is not the
# browser, even though it uses a Chromium window class).
SHARED_CLASSES = ("chrome_widgetwin", "applicationframewindow", "sunawtframe")


def detect(window_class: str = "", process: str = "") -> AppEntry | None:
    """Which registered app a live window belongs to. Process first, then class."""
    proc = (process or "").lower()
    cls = (window_class or "").lower()
    if proc:
        for app in REGISTRY:
            if any(d.lower() in proc for d in app.detect):
                return app
    if cls and not any(shared in cls for shared in SHARED_CLASSES):
        for app in REGISTRY:
            if any(d.lower() in cls for d in app.detect):
                return app
    return None


def _named_file(task: str) -> str:
    m = PATH_RE.search(task)
    if m:
        return m.group(1).strip()
    m = FILE_RE.search(task)
    return m.group(0).strip() if m else ""


def _text_after_colon(task: str) -> str:
    for sep in (":", "：", "="):
        if sep in task:
            return task.split(sep, 1)[1].strip().strip('"').strip("«»")
    return ""


OPEN_VERBS = ("افتح", "افتحلي", "شغل", "شغلي", "open", "launch", "start", "run")


def _open_target(task: str) -> str:
    """What is left of the sentence once the verb and the word "program" are gone."""
    words = [w for w in (task or "").split() if w.strip()]
    while words and words[0].strip(":،,.!").lower() in OPEN_VERBS:
        words.pop(0)
    while words and words[0] in ("برنامج", "تطبيق", "برنامجي", "البرنامج"):
        words.pop(0)
    return " ".join(words).strip(" :،,.!؟")


def resolve(task: str, hint: str = "", platform: str = "windows") -> Resolution:
    """Decide how this task should be done, and say why."""
    # the machine's own actions first: they are asked for with their own words, and one of
    # them (locking) must never be reached by a sentence that only looks like it
    from . import systemops

    sys_intent = systemops.read_system(task)
    if sys_intent:
        if systemops.negated(task):
            return Resolution(kind="none", system="",
                              why="مش هعملها: الجملة فيها نهي")
        return Resolution(kind="system", system=sys_intent, steps_saved=4,
                          why={"screenshot": "لقطة الشاشة = صورة واحدة، من غير أي نافذة",
                               "lock": "قفل الجهاز = نداء واحد",
                               "volume_up": "الصوت = زرار واحد",
                               "volume_down": "الصوت = زرار واحد"}.get(sys_intent, "أمر مباشر"))
    meaning = intent_mod.read(task)
    if not meaning.intent or meaning.negated or meaning.others:
        return Resolution(kind="screen", why="الجملة مش واضحة كفاية لأمر مباشر")
    app = find_app(task) or find_app(hint)

    if meaning.intent == "write" and app is not None and app.key == "notepad":
        text = _text_after_colon(task)
        if text:
            return Resolution(kind="command", app=app, steps_saved=3,
                              why="الكتابة في المفكرة = كتابة ملف نص وفتحه، من غير نافذة",
                              command=Command(program=app.program, args=["{file}"],
                                              intent="write", writes="{file}",
                                              why="أكتب النص في ملف وأفتحه في المفكرة"))
        return Resolution(kind="screen", app=app, why="الكلام مفيهوش نص واضح أكتبه")

    if meaning.intent == "dismiss":
        # closing is never a guess and never a title: the process decides, and the
        # window is asked to close so unsaved work still gets its own prompt
        from .launcher import resolve_close

        found = resolve_close(task, app=app)
        if found.get("kind") == "one":
            return Resolution(kind="command", app=app, steps_saved=2,
                              why=found.get("why") or "قفل البرنامج أمر مباشر، وبيتأكد الأول",
                              command=Command(program="aphone-close",
                                              args=[found["program"]], intent="close",
                                              why=f"أقفل {found.get('name') or found['program']}"))
        return Resolution(kind="refuse", app=app,
                          why=found.get("why") or "مش هقفل حاجة مش متأكد منها")

    if meaning.intent == "open" and app is not None:
        target = _named_file(task)
        args = [target] if target else []
        return Resolution(kind="command", app=app, steps_saved=2,
                          why=f"فتح {app.name_ar} أمر مباشر",
                          command=Command(program=app.program, args=args, intent="open",
                                          why=f"أفتح {app.name_ar}" + (" على الملف المطلوب" if target else "")))

    if meaning.intent == "open" and app is None:
        # nothing curated by that name: ask what is actually installed, which is where
        # every program the person installed actually appears
        from .launcher import resolve_open

        target = _open_target(task)
        if target:
            found = resolve_open(target)
            if found["kind"] == "one":
                c = found["candidates"][0]
                return Resolution(kind="command", steps_saved=2, why=found["why"],
                                  command=Command(program=c["program"],
                                                  args=list(c.get("args") or []),
                                                  intent="open", why=f"أفتح {c['name']}"))
            if found["kind"] == "many":
                return Resolution(kind="choose", options=found["candidates"], why=found["why"])
            return Resolution(kind="none", why=found["why"])

    if meaning.intent == "find":
        target = _named_file(task)
        if target:
            folder = _folder_hint(task) or os.path.expanduser("~")
            return Resolution(kind="command", app=app, steps_saved=3,
                              why="الدوران على ملف اسمه معروف = بحث في المجلد، مش نافذة",
                              command=Command(program="aphone-find", args=[target, folder],
                                              intent="find",
                                              why=f"أدور على {target} في {folder}"))

    return Resolution(kind="screen", app=app,
                      why="مفيش أمر بيعمل الحاجة دي، هشتغل على الشاشة")


def _folder_hint(task: str) -> str:
    for word, path in (("سطح المكتب", "Desktop"), ("التنزيلات", "Downloads"),
                       ("المستندات", "Documents")):
        if word in task:
            return os.path.join(os.path.expanduser("~"), path)
    return ""


URL_PREFIXES = ("https://", "http://", "about:")


def is_url(program: str) -> bool:
    """A site from our own fixed table, or the default browser. Never built from words."""
    return (program or "").startswith(URL_PREFIXES)


def is_shortcut(program: str) -> bool:
    """A Start Menu shortcut that is itself the target: a Store app or an installed web app."""
    return (program or "").lower().endswith(".lnk")


def check(command: Command, allow_write: bool = False) -> tuple[bool, str]:
    """Refuse anything outside the table before it runs."""
    known = {a.program for a in REGISTRY} | {"aphone-find", "aphone-close"}
    if is_url(command.program):
        return True, "تمام"
    if is_shortcut(command.program):
        if os.path.exists(command.program):
            return True, "تمام"
        return False, "الاختصار ده مش موجود على الجهاز"
    if command.program not in known:
        return False, f"البرنامج ده مش في القائمة: {command.program}"
    if any(str(a).startswith("-") and command.program != "aphone-find" for a in command.args):
        return False, "فيه باراميتر غريب في الأمر"
    if command.writes and not allow_write:
        return False, "الأمر ده بيكتب ملف، محتاج موافقة"
    if command.writes and os.path.exists(command.writes):
        return False, "الملف موجود بالفعل، مش هكتب فوقه"
    return True, "تمام"


def run(command: Command, timeout: float = 20.0, runner=None, spawner=None) -> dict:
    """Run one command without a shell and report exactly what happened."""
    ok, why = check(command, allow_write=bool(command.writes))
    if not ok:
        return {"ok": False, "reason": why}
    if command.program == "aphone-close":
        from . import closer

        target = (command.args or [""])[0]
        out = closer.close(target, name=target)
        return {"ok": bool(out.get("ok")), "closed": out.get("closed", 0),
                "still_open": out.get("still_open", []),
                "reason": out.get("why") or "", "detached": True}
    if is_url(command.program):
        # the site table is ours and the address is fixed; the browser is the system's
        import webbrowser
        try:
            opened = webbrowser.open(command.program)
        except Exception as exc:
            return {"ok": False, "reason": f"المتصفح مافتحش الصفحة: {exc}"}
        return {"ok": bool(opened), "opened": command.program, "detached": True}
    if is_shortcut(command.program):
        # a Store app or an installed web app: the shell opens the shortcut the Start
        # Menu shows, which is the same thing a click on it does
        try:
            opener = spawner or getattr(os, "startfile", None)
            if opener is None:
                return {"ok": False, "reason": "فتح الاختصارات محتاج ويندوز"}
            opener(command.program)
        except OSError as exc:
            return {"ok": False, "reason": f"الاختصار مافتحش: {exc}"}
        return {"ok": True, "launched": command.program, "detached": True}
    if command.intent == "open" and runner is None:
        # A program the user is meant to see is not a command that finishes. Waiting for
        # notepad.exe to exit meant "open Notepad" sat there for the whole timeout and
        # then killed the window it had just opened, and reported a failure.
        spawner = spawner or subprocess.Popen
        try:
            proc = spawner([command.program] + [str(a) for a in command.args], shell=False)
        except FileNotFoundError:
            return {"ok": False, "reason": f"مش لاقي البرنامج: {command.program}"}
        except OSError as exc:
            return {"ok": False, "reason": f"الأمر ماشتغلش: {exc}"}
        return {"ok": True, "launched": getattr(proc, "pid", None), "detached": True}
    runner = runner or subprocess.run
    try:
        res = runner([command.program] + [str(a) for a in command.args],
                     capture_output=True, timeout=timeout, shell=False)
    except FileNotFoundError:
        return {"ok": False, "reason": f"مش لاقي البرنامج: {command.program}"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "الأمر خد وقت أطول من المسموح"}
    except OSError as exc:
        return {"ok": False, "reason": f"الأمر ماشتغلش: {exc}"}
    out = (res.stdout or b"").decode("utf-8", "replace")
    err = (res.stderr or b"").decode("utf-8", "replace")
    return {"ok": res.returncode == 0, "code": res.returncode,
            "stdout": out[-4000:], "stderr": err[-2000:]}
