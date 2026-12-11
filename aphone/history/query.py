"""Turning a question about the past into rows, and rows into an answer that cites.

The split is the point. The model reads the sentence and says *which slice* to
look at - a day, an afternoon, an app, a couple of words. The store says what
actually happened in that slice. The answer is assembled from rows, and every
sentence in it names the row and the time it came from.

So the model can be wrong about the slice and the answer is still honest: it will
say there is nothing there. The model cannot make the answer say something that is
not in a row, because it never writes the answer.

Deterministic parsing comes first and the model second, for two reasons: the
common questions ("today", "yesterday afternoon", "what did I do on Tuesday") are
cheap and exact without it, and a machine with no model installed still gets a
history that works.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import lexicon
from .store import Store

# ---------------------------------------------------------------- vocabulary

DAY_WORDS = {
    "today": 0, "النهاردة": 0, "اليوم": 0, "دلوقتي": 0,
    "yesterday": 1, "امبارح": 1, "أمس": 1, "امس": 1,
}
WEEKDAYS = {
    "monday": 0, "الاثنين": 0, "الاتنين": 0,
    "tuesday": 1, "الثلاثاء": 1, "التلات": 1,
    "wednesday": 2, "الأربعاء": 2, "الاربع": 2,
    "thursday": 3, "الخميس": 3,
    "friday": 4, "الجمعة": 4,
    "saturday": 5, "السبت": 5,
    "sunday": 6, "الأحد": 6, "الاحد": 6,
}
PARTS = {           # name -> (start hour, end hour)
    "morning": (6, 12), "this morning": (6, 12), "الصبح": (6, 12), "صباح": (6, 12),
    "afternoon": (12, 18), "بعد الضهر": (12, 18), "الضهر": (12, 18),
    "evening": (18, 24), "tonight": (18, 24), "بالليل": (18, 24), "مسا": (18, 24),
    "night": (18, 24), "last night": (18, 24), "امبارح بالليل": (18, 24),
}
APPS = {
    "whatsapp": "WhatsApp", "واتس": "WhatsApp", "واتساب": "WhatsApp",
    "telegram": "Telegram", "تليجرام": "Telegram", "تلجرام": "Telegram",
    "notepad": "Notepad", "المفكرة": "Notepad", "مفكرة": "Notepad",
    "chrome": "chrome", "كروم": "chrome", "browser": "chrome",
    "word": "WINWORD", "وورد": "WINWORD",
    "excel": "EXCEL", "اكسل": "EXCEL", "إكسل": "EXCEL",
    "settings": "Settings", "الإعدادات": "Settings", "الاعدادات": "Settings",
    "files": "explorer", "الملفات": "explorer", "فايلز": "explorer",
    "phone": "dialer", "التليفون": "dialer", "messages": "mms",
    "الرسايل": "mms", "sms": "mms",
}
STOP = set("""
a an the and or to of on in at for with from my me i we you it this that was were did do does
didn't what when where how which who whose is are be been being have has had
send sent sent sending write wrote typed type click clicked open opened tap tapped
go went got get make made
""".split())
STOP_AR = set("""
من في على عن إلى الى ان أن إني اني كان كانت هو هي احنا انا أنا عملت عمل ايه إيه فين امتى
امتى لما اللي التي الذي كان فيه فيها ده دي دة دا
""".split())
ACTION_WORDS = {
    "type": ("type", "typed", "كتبت", "كتب", "طبعت"),
    "tap": ("tap", "tapped", "click", "clicked", "دوست", "داس", "ضغطت"),
    "scroll": ("scroll", "scrolled", "نزلت", "طلعت"),
    "done": ("finished", "done", "خلصت", "انتهيت"),
}

_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")
_SENTINELS = {"", "empty", "none", "null", "nil", "-", "n/a", "لا شيء", "ولا حاجة"}


@dataclass
class Question:
    raw: str
    since: float | None = None
    until: float | None = None
    app: str = ""
    terms: list[str] = field(default_factory=list)
    # The same words in the other language. His apps are a mix: the question is in
    # Egyptian Arabic and half the screens are in English, and a search that cannot
    # cross that line is a demo, not a memory.
    alt_terms: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    how: str = "parsed"          # parsed | model | parsed (model: ...)
    note: str = ""

    def window(self) -> str:
        if self.since is None and self.until is None:
            return "كل السجل"
        lo = datetime.fromtimestamp(self.since).strftime("%Y-%m-%d %H:%M") if self.since else "البداية"
        hi = datetime.fromtimestamp(self.until).strftime("%Y-%m-%d %H:%M") if self.until else "الآن"
        return f"من {lo} إلى {hi}"

    def to_dict(self) -> dict:
        return {"question": self.raw, "since": self.since, "until": self.until,
                "app": self.app, "terms": self.terms, "alt_terms": self.alt_terms,
                "actions": self.actions,
                "how": self.how, "window": self.window(), "note": self.note}


def _day_start(now: datetime, back_days: int) -> datetime:
    d = (now - timedelta(days=back_days)).replace(hour=0, minute=0, second=0, microsecond=0)
    return d


def _last_weekday(now: datetime, weekday: int) -> datetime:
    back = (now.weekday() - weekday) % 7
    return _day_start(now, back)


def _span(day: datetime, part, now: datetime) -> tuple[float, float]:
    """The window, clamped, and never in the future: "tonight" asked at noon means
    last night, because the past is what the store has."""
    start_h, end_h = part if part else (0, 24)
    start = day.replace(hour=start_h, minute=0, second=0, microsecond=0)
    end = day.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=end_h, seconds=-1)
    if start > now:
        start = (start - timedelta(days=1))
        end = (end - timedelta(days=1))
    return start.timestamp(), end.timestamp()


def parse(question: str, now: datetime | None = None) -> Question:
    """The sentence, without a model. Exact for dates, apps and words."""
    now = now or datetime.now()
    q = Question(raw=question)
    low = question.lower()
    words = re.findall(r"[\w\u0600-\u06FF]+", low)

    # --- the day
    day: datetime | None = None
    for w, back in DAY_WORDS.items():
        if w in low:
            day = _day_start(now, back)
            break
    if day is None:
        for w, idx in WEEKDAYS.items():
            if w in low:
                day = _last_weekday(now, idx)
                break
    iso = _ISO.search(low)
    if iso:
        try:
            day = datetime.strptime(iso.group(0), "%Y-%m-%d")
        except ValueError:
            pass

    # --- the part of it
    part = None
    for w, span in PARTS.items():
        if w in low:
            part = span
            break

    if day is not None:
        q.since, q.until = _span(day, part, now)
    elif part is not None:
        # "this afternoon" with no day means today, unless today has not got there
        q.since, q.until = _span(now.replace(minute=0, second=0, microsecond=0), part, now)

    # --- the app
    for w, app in APPS.items():
        if w in low:
            q.app = app
            break

    # --- the action
    for name, variants in ACTION_WORDS.items():
        if any(v in low for v in variants):
            q.actions.append(name)

    # --- the words that are left
    terms: list[str] = []
    for w in re.findall(r"[\w\u0600-\u06FF]{2,}", question):
        lw = w.lower()
        if lw in STOP or lw in STOP_AR or lw in DAY_WORDS or lw in WEEKDAYS:
            continue
        if lw in APPS or lw in PARTS:
            continue
        if any(lw in v for variants in ACTION_WORDS.values() for v in variants):
            continue
        if lw.isdigit() and len(lw) < 4:
            continue
        if w not in terms:
            terms.append(w)
    q.terms = terms[:6]
    return q


MODEL_PROMPT = """You turn a question about the past into a search window. Answer with JSON only.

{"since": "YYYY-MM-DD or empty", "until": "YYYY-MM-DD or empty",
 "part": "morning|afternoon|evening|empty", "app": "app name or empty",
 "terms": ["the words that name the thing"],
 "terms_alt": ["those same words, translated"]}

Rules:
- copy nothing from this instruction into the answer
- keep "terms" in the language the question was written in
- "terms_alt" is the same words in the other language: Arabic to English, English to
  Arabic. The screen may be in either. Nouns only, no verbs, no dates
- if you cannot translate a word, leave it out of terms_alt rather than inventing one
- if the question has no date, leave since and until empty

question: """


def interpret(question: str, call=None, now: datetime | None = None) -> Question:
    """The model narrows the slice; it never supplies a fact."""
    q = parse(question, now=now)
    if call is None:
        return q
    try:
        raw = call(MODEL_PROMPT + question)
    except Exception as exc:
        q.how = f"parsed (model failed: {type(exc).__name__})"
        return q
    data = _json_from(raw)
    if not isinstance(data, dict):
        q.how = "parsed (model did not answer JSON)"
        q.note = str(raw)[:120]
        return q
    now = now or datetime.now()
    try:
        since, until = data.get("since") or "", data.get("until") or ""
        if since:
            d = datetime.strptime(since[:10], "%Y-%m-%d")
            part = PARTS.get(str(data.get("part") or "").lower())
            q.since, q.until = _span(d, part, now)
        elif until:
            d = datetime.strptime(until[:10], "%Y-%m-%d")
            q.until = d.replace(hour=23, minute=59, second=59).timestamp()
        app = str(data.get("app") or "").strip()
        # a small model answers "empty" when it means nothing, and a made-up app name
        # would filter the search down to no rows at all
        if app and app.lower() not in _SENTINELS:
            q.app = app
        terms = [str(t).strip() for t in (data.get("terms") or []) if str(t).strip()]
        if terms:
            q.terms = terms[:6]
        alt = [str(t).strip() for t in (data.get("terms_alt") or []) if str(t).strip()]
        q.alt_terms = [t for t in alt if t not in q.terms][:6]
        q.how = "model"
    except Exception as exc:
        q.how = f"parsed (model JSON unusable: {type(exc).__name__})"
    return q


def _json_from(raw: str):
    """The JSON object in the output, whatever the model printed around it.

    llama-cli prints a banner and a timing line around the answer, and both contain
    braces. Taking the first "{" to the last "}" spans all of it and parses nothing,
    which is how a correct answer looked like a broken one.
    """
    if isinstance(raw, dict):
        return raw
    text = str(raw or "")
    end = text.rfind("}")
    while end >= 0:
        start = text.rfind("{", 0, end)
        while start >= 0:
            try:
                obj = json.loads(text[start:end + 1])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
            start = text.rfind("{", 0, start)
        end = text.rfind("}", 0, end)
    return None


# ------------------------------------------------------------------- answers

@dataclass
class Answer:
    question: Question
    rows: list[dict]
    how: str                      # fts5 | like | no terms
    total_scanned: int = 0

    @property
    def found(self) -> bool:
        return bool(self.rows)

    def cite(self, row: dict) -> str:
        ts = datetime.fromtimestamp(row["ts"]).strftime("%Y-%m-%d %H:%M:%S")
        bits = [f"سطر {row['id']}", ts]
        where = " · ".join(x for x in (row.get("app", ""), row.get("window", "")) if x)
        if where:
            bits.append(where)
        return " · ".join(bits)

    def line(self, i: int, row: dict) -> str:
        what = []
        if row.get("action"):
            what.append(row["action"])
        if row.get("target"):
            what.append(f'"{row["target"]}"')
        if row.get("arg"):
            what.append(f'«{row["arg"]}»')
        head = f"{i}) {self.cite(row)}"
        body = " ".join(what) or row.get("outcome", "") or "(ملاحظة)"
        tail = []
        if row.get("ok") is not None:
            tail.append("نجح" if row["ok"] else "فشل")
        if row.get("changed"):
            tail.append("الشاشة اتغيرت")
        if row.get("verify"):
            tail.append("التحقق: " + row["verify"])
        if row.get("tree_hash"):
            tail.append("شجرة " + row["tree_hash"])
        return head + "\n     " + body + (("  ·  " + " · ".join(tail)) if tail else "")

    def render(self, limit: int = 10) -> str:
        q = self.question
        lines = [f"السؤال: {q.raw}"]
        looked = [f"بحثت في: {q.window()}"]
        if q.app:
            looked.append("التطبيق: " + q.app)
        if q.terms:
            looked.append("الكلمات: " + "، ".join(q.terms))
        if q.alt_terms:
            looked.append("وباللغة التانية: " + "، ".join(q.alt_terms))
        if q.actions:
            looked.append("النوع: " + "، ".join(q.actions))
        lines.append(" | ".join(looked))
        if not self.rows:
            lines.append("مفيش في السجل حاجة تطابق ده. مش هخمّن.")
            return "\n".join(lines)
        lines.append(f"لقيت {len(self.rows)}:")
        for i, row in enumerate(self.rows[:limit], 1):
            lines.append("  " + self.line(i, row))
        if len(self.rows) > limit:
            lines.append(f"  و{len(self.rows) - limit} كمان (زوّد --limit).")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"question": self.question.to_dict(), "how": self.how,
                "count": len(self.rows), "rows": self.rows}


def answer(store: Store, question: str, call=None, limit: int = 20,
           now: datetime | None = None) -> Answer:
    q = interpret(question, call=call, now=now)
    # the list first: it is right every time, and the model is asked for the rest
    known = lexicon.translate_terms(q.terms)
    for w in known:
        if w not in q.terms and w not in q.alt_terms:
            q.alt_terms.append(w)
    if q.app and not store.knows_app(q.app):
        q.note = (q.note + " " if q.note else "") + f"التطبيق «{q.app}» مش معروف، ابحث من غيره"
        q.app = ""
    rows, how = store.search(q.terms, limit=limit, since=q.since, until=q.until, app=q.app)
    if q.alt_terms:
        # the other language, searched separately and merged: one row that matches
        # either set is a row that matches the question
        more, how_alt = store.search(q.alt_terms, limit=limit, since=q.since,
                                     until=q.until, app=q.app)
        seen = {r["id"] for r in rows}
        rows += [r for r in more if r["id"] not in seen]
        rows.sort(key=lambda r: r["ts"], reverse=True)
        rows = rows[:limit]
        how = how if how_alt == how else f"{how}+{how_alt}"
    if q.actions:
        rows = [r for r in rows if r.get("action") in q.actions] or rows
    if not q.terms:
        # nothing to match on: the window is the question
        rows = store.events(limit=limit, since=q.since, until=q.until, app=q.app)
        how = "window"
    return Answer(question=q, rows=rows, how=how)
