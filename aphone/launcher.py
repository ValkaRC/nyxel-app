"""Open the program a person names, from what is actually installed.

Two sources, in this order: a short curated list for the things that have no Start Menu entry
worth matching (the calculator, Explorer, Settings), and the Start Menu itself, per-user and
all-users, which is where nearly every installed program appears. A shortcut is resolved to its
target and the target is launched, so nothing depends on the shell.

The matching is deliberately conservative: an exact or normalized name first, then a fuzzy score
with a floor. Several matches are returned as several - the caller asks instead of picking - and
no match returns nothing plus a few names it could open, because "مش لاقيه" on its own is the
worst answer.
"""
from __future__ import annotations

import os
import struct
import unicodedata
from difflib import SequenceMatcher

# things Windows has that are not reliably in the Start Menu, with how people say them
BUILTINS: list[dict] = [
    {"key": "calc", "program": "calc.exe",
     "names": ["الحاسبة", "آلة حاسبة", "حاسبة", "الاله الحاسبه", "calculator", "calc"]},
    {"key": "paint", "program": "mspaint.exe",
     "names": ["الرسام", "رسام", "paint", "mspaint", "الرسام 3d"]},
    {"key": "explorer", "program": "explorer.exe",
     "names": ["الملفات", "مستكشف الملفات", "الملف ات", "my files", "file explorer", "explorer"]},
    {"key": "settings", "program": "explorer.exe", "args": ["ms-settings:"],
     "names": ["الإعدادات", "الاعدادات", "settings", "ضبط"]},
    {"key": "taskmgr", "program": "taskmgr.exe",
     "names": ["إدارة المهام", "ادارة المهام", "مدير المهام", "task manager", "taskmgr"]},
    {"key": "cmd", "program": "cmd.exe",
     "names": ["موجه الأوامر", "موجه الاوامر", "الكونسول", "command prompt", "cmd"]},
    {"key": "snip", "program": "SnippingTool.exe",
     "names": ["أداة القصاصة", "القصاصة", "snipping tool", "snip"]},
    {"key": "charmap", "program": "charmap.exe",
     "names": ["خريطة الرموز", "character map", "charmap"]},
    {"key": "notepad", "program": "notepad.exe",
     "names": ["المفكرة", "مفكرة", "notepad"]},
]

# a shortcut whose name starts with one of these is an uninstaller or a readme, not a program
SKIP_PREFIXES = ("uninstall", "remove", "readme", "read me", "help", "help center",
                 "documentation", "website", "homepage", "license", "changelog",
                 "إلغاء التثبيت", "تعليمات")

# how people actually say the English programs in Arabic: the transliteration is not a fuzzy
# match for the Latin name, so it is a table, not a score
ALIASES = {
    "كروم": ["chrome", "google chrome"],
    "وورد": ["word", "microsoft word"],
    "اكسل": ["excel", "microsoft excel"],
    "اكسيل": ["excel", "microsoft excel"],
    "بوربوينت": ["powerpoint"],
    "تليجرام": ["telegram"],
    "واتساب": ["whatsapp"],
    "فوتوشوب": ["photoshop"],
    "كود": ["code", "visual studio code", "vs code"],
    "ادج": ["edge", "microsoft edge"],
    "فايرفوكس": ["firefox"],
    "سبوتيفاي": ["spotify"],
    "نوتباد": ["notepad"],
    "في ال سي": ["vlc"],
    "زوم": ["zoom"],
    "سلاك": ["slack"],
    "ديسكورد": ["discord"],
    "تيرمينال": ["terminal", "windows terminal"],
    "الطرفيه": ["terminal", "windows terminal"],
    "الخرايط": ["maps", "windows maps"],
    "خرايط": ["maps", "windows maps"],
    "جهات الاتصال": ["people", "contacts"],
    "الصور": ["photos", "gallery"],
    "الكاميرا": ["camera"],
}

# Sites, by their real address, from this table only: a sentence about a site opens that
# site in the default browser, and nothing here is ever built from the words the user said.
SITES = {
    "يوتيوب": ("يوتيوب", "https://www.youtube.com/"),
    "youtube": ("يوتيوب", "https://www.youtube.com/"),
    "فيسبوك": ("فيسبوك", "https://www.facebook.com/"),
    "facebook": ("فيسبوك", "https://www.facebook.com/"),
    "انستجرام": ("انستجرام", "https://www.instagram.com/"),
    "instagram": ("انستجرام", "https://www.instagram.com/"),
}

# "open the browser" with nothing named: the default browser, on a blank page
DEFAULT_BROWSER = ("متصفح", "about:blank")

FUZZY_FLOOR = 0.74


CLOSE_VERBS = ("اقفل", "اقفلي", "قفل", "اغلق", "أغلق", "close", "quit", "exit")


def close_target(task: str) -> str:
    """What is left of the sentence once the closing verb is gone."""
    words = [w for w in (task or "").split() if w.strip()]
    while words and words[0].strip(":،,.!").lower() in CLOSE_VERBS:
        words.pop(0)
    while words and words[0] in ("برنامج", "تطبيق", "البرنامج", "برنامجي"):
        words.pop(0)
    return " ".join(words).strip(" :،,.!؟")


def resolve_close(task: str, app=None) -> dict:
    """Which program the words name, for closing it. Never a title, never a guess.

    Closing is matched by the process that owns the window, so this answers with an
    executable name or refuses. A site is refused because it lives inside the browser,
    and a shortcut that has no local target is refused because there is nothing to
    match a process against.
    """
    if app is not None:
        return {"kind": "one", "program": app.program, "name": app.name_ar,
                "why": f"قفل {app.name_ar} = إغلاق نوافذه هو بالظبط"}
    target = close_target(task)
    if not target:
        return {"kind": "refused", "why": "مش عارف أقفل إيه بالظبط"}
    folded = unicodedata.normalize("NFKC", target).strip().lower()
    for word, (label, url) in SITES.items():
        if unicodedata.normalize("NFKC", word).strip().lower() == folded:
            return {"kind": "refused",
                    "why": f"{label} جوه المتصفح، مش برنامج لوحده. أقفل المتصفح لو عايز."}
    if folded in ("متصفح", "browser", "الانترنت"):
        return {"kind": "refused",
                "why": "المتصفح مش برنامج واحد عندي، ومش هقفل حاجة مش متأكد منها."}
    for entry in BUILTINS:
        names = {unicodedata.normalize("NFKC", n).strip().lower() for n in entry["names"]}
        if folded in names:
            return {"kind": "one", "program": entry["program"], "name": entry["key"],
                    "why": f"قفل {entry['key']} = إغلاق نوافذه هو بالظبط"}
    found = resolve_open(target)
    if found.get("kind") == "one":
        cand = found["candidates"][0]
        program = cand.get("program") or ""
        if program.lower().endswith(".lnk") or not program:
            return {"kind": "refused",
                    "why": f"{cand.get('name') or target} اختصار مش برنامج، ومش هقفل حاجة مش متأكد منها."}
        return {"kind": "one", "program": os.path.basename(program), "name": cand.get("name") or target,
                "why": f"قفل {cand.get('name') or target} = إغلاق نوافذه هو بالظبط"}
    if found.get("kind") == "many":
        names = "، ".join(c.get("name", "") for c in found["candidates"][:3])
        return {"kind": "refused", "why": f"فيه أكتر من برنامج بالاسم ده ({names})، حدد واحد."}
    return {"kind": "refused", "why": found.get("why") or f"مش لاقي برنامج اسمه {target}"}


def start_menu_roots() -> list[str]:
    """Both Start Menu folders, per-user first. Empty off Windows."""
    if os.name != "nt":
        return []
    out = []
    appdata = os.environ.get("APPDATA", "")
    programdata = os.environ.get("PROGRAMDATA", "")
    if appdata:
        out.append(os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs"))
    if programdata:
        out.append(os.path.join(programdata, "Microsoft", "Windows", "Start Menu", "Programs"))
    return [p for p in out if os.path.isdir(p)]


def _lnk_parts(path: str) -> tuple[str, bool]:
    """(local target, whether the shortcut names a local file at all)."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return "", False
    if len(data) < 76 or struct.unpack_from("<I", data, 0)[0] != 0x4C:
        return "", False
    flags = struct.unpack_from("<I", data, 20)[0]
    unicode_strings = bool(flags & 0x80)
    off = 76
    if flags & 0x1:
        if len(data) < off + 2:
            return "", False
        idl = struct.unpack_from("<H", data, off)[0]
        off += 2 + idl
    if not flags & 0x2:
        return "", False
    if len(data) < off + 8:
        return "", False
    base = off
    size, header = struct.unpack_from("<II", data, base)
    if size <= 0 or base + size > len(data) or header < 0x1C:
        return "", False
    info_flags = struct.unpack_from("<I", data, base + 8)[0]
    local_off = struct.unpack_from("<I", data, base + 16)[0]
    suffix_off = struct.unpack_from("<I", data, base + 24)[0]

    def ansi(at: int) -> str:
        end = data.find(b"\x00", at)
        if at <= 0 or at >= len(data):
            return ""
        chunk = data[at:end if end != -1 else len(data)]
        for enc in ("mbcs", "utf-8", "cp1256", "latin-1"):
            try:
                return chunk.decode(enc)
            except Exception:
                continue
        return ""

    if not info_flags & 0x1 or not local_off:
        return "", False
    local = ansi(base + local_off)
    if not local:
        return "", False
    suffix = ""
    if suffix_off:
        at = base + suffix_off
        if unicode_strings:
            end = at
            while end + 1 < len(data) and data[end:end + 2] != b"\x00\x00":
                end += 2
            suffix = data[at:end].decode("utf-16-le", "replace")
        else:
            suffix = ansi(at)
    return local + suffix, True


def parse_lnk(path: str) -> str:
    """The local target of a .lnk, or "" when it has none we can launch directly."""
    return _lnk_parts(path)[0]


def normalize(text: str) -> str:
    """Comparable form: no diacritics, unified alef/yaa/taa, no leading ال, collapsed spaces."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ئ", "ي"), ("ؤ", "و"),
                 ("ة", "ه"), ("ـ", "")):
        t = t.replace(a, b)
    t = t.strip().lower()
    t = "".join(c if c.isalnum() or c.isspace() else " " for c in t)
    t = " ".join(t.split())
    if t.startswith("ال") and len(t) > 3:
        t = t[2:]
    return t


def alias_variants(query: str) -> list[str]:
    """The Latin names this Arabic word stands for, matched through the same normalization.

    The table is written the way a person writes (الصور، الكاميرا) and the query arrives
    the way a person says it; both are normalized before they are compared, or half the
    table silently does nothing.
    """
    key = normalize(query)
    if key in _ALIAS_INDEX:
        return list(_ALIAS_INDEX[key])
    return []


_ALIAS_INDEX = {normalize(k): v for k, v in ALIASES.items()}
_SITE_INDEX = {normalize(k): v for k, v in SITES.items()}


def installed(roots: list[str] | None = None) -> list[dict]:
    """Every launchable program the Start Menu shows, with its resolved target."""
    roots = start_menu_roots() if roots is None else roots
    found: dict[str, dict] = {}
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if not f.lower().endswith(".lnk"):
                    continue
                name = os.path.splitext(f)[0]
                if normalize(name).startswith(SKIP_PREFIXES):
                    continue
                path = os.path.join(dirpath, f)
                target, has_local = _lnk_parts(path)
                if target and os.path.exists(target):
                    entry = {"name": name, "program": target, "source": "start menu",
                             "lnk": path}
                elif not has_local:
                    # a Store app or an installed web app: the shortcut itself is the
                    # target and the shell opens it. Still something the Start Menu shows,
                    # which is the rule; a shortcut whose file is missing is not kept.
                    entry = {"name": name, "program": path,
                             "source": "start menu (app shortcut)", "lnk": path}
                else:
                    continue
                found.setdefault(normalize(name), entry)
    return sorted(found.values(), key=lambda e: e["name"].lower())


def _score(query: str, name: str) -> float:
    q, n = normalize(query), normalize(name)
    if not q or not n:
        return 0.0
    if q == n:
        return 1.0
    if n.startswith(q) or q.startswith(n):
        return 0.92
    if q in n:
        return 0.86
    return SequenceMatcher(None, q, n).ratio()


def match(query: str, entries: list[dict], builtins: list[dict] | None = None) -> list[dict]:
    """Every program that plausibly answers to this name, best first."""
    builtins = BUILTINS if builtins is None else builtins
    variants = [query] + alias_variants(query)
    scored: list[dict] = []
    for b in builtins:
        best = max([_score(v, n) for v in variants for n in b["names"]] or [0.0])
        if best >= FUZZY_FLOOR:
            scored.append({"name": b["names"][0], "program": b["program"],
                           "args": list(b.get("args") or []),
                           "source": "built in", "score": round(best, 3)})
    for e in entries:
        s = max(_score(v, e["name"]) for v in variants)
        if s >= FUZZY_FLOOR:
            scored.append({"name": e["name"], "program": e["program"], "args": [],
                           "source": e["source"], "score": round(s, 3)})
    scored.sort(key=lambda r: (-r["score"], r["name"].lower()))
    # one entry per program, keeping the best score
    seen: dict[str, dict] = {}
    for r in scored:
        seen.setdefault(r["program"].lower(), r)
    return list(seen.values())


def resolve_open(query: str, entries: list[dict] | None = None) -> dict:
    """(kind, candidates, why): one program, several to choose from, or none."""
    entries = installed() if entries is None else entries
    hits = match(query, entries)
    if not hits:
        key = normalize(query)
        site = _SITE_INDEX.get(key)
        if site:
            name, url = site
            return {"kind": "one", "why": f"أفتح {name} في المتصفح",
                    "candidates": [{"name": name, "program": url, "args": [],
                                    "source": "site table", "score": 1.0}]}
        if key in ("متصفح", "browser", "المتصفح"):
            name, url = DEFAULT_BROWSER
            return {"kind": "one", "why": "أفتح المتصفح الافتراضي",
                    "candidates": [{"name": name, "program": url, "args": [],
                                    "source": "default browser", "score": 1.0}]}
    if not hits:
        names = [e["name"] for e in entries[:6]]
        why = (f"مش لاقي برنامج اسمه «{query}». "
               f"أقدر أفتح مثلاً: {', '.join(names) if names else 'المفكرة، الحاسبة، الرسام'}")
        return {"kind": "none", "candidates": [], "why": why}
    # an exact name wins outright; anything short of exact that has a rival is a question,
    # because opening the wrong program is worse than one more line of dialogue
    if len(hits) > 1 and (hits[0]["score"] < 1.0
                          or abs(hits[0]["score"] - hits[1]["score"]) < 0.05):
        return {"kind": "many", "candidates": hits[:6],
                "why": "فيه أكتر من برنامج يشبه الاسم ده"}
    return {"kind": "one", "candidates": hits[:1], "why": f"فتح {hits[0]['name']}"}
