"""The words that cross the line, kept as a list because the model could not be trusted with them.

Measured on the model this product ships, Qwen3-1.7B, on 2026-12-10:

    Arabic to English  ["الفاتورة","التقرير","أحمد"] -> ["@", "report", "Ahmed"]
    English to Arabic  ["invoice","report","Ahmed"]  -> ["invoice","report","Ahmed"]

One word corrupted, one direction simply echoed back. A 1.7B model is not a
translator, and building the memory's cross-language search on it would be building
on something that works in a demo and fails in his apps.

So the common nouns are a list. It is small, it is deterministic, it costs nothing
to run, and it covers what actually appears on a screen: the things people name.
The model is still asked, and whatever it offers is searched too - when it is right
it adds a word, when it is wrong it adds nothing that matches.

Matching ignores the definite article (ال), harakat, and the alef/ya/ta-marbuta
variants, because the same word is written four ways in the same conversation.
"""
from __future__ import annotations

from .store import normalize_ar

# (arabic, english). Kept alphabetical by the English side so it stays readable.
PAIRS: list[tuple[str, str]] = [
    ("حساب", "account"), ("إعدادات", "settings"), ("اعدادات", "settings"),
    ("مرفق", "attachment"), ("مرفقات", "attachments"), ("صوت", "audio"),
    ("بطارية", "battery"), ("مدونة", "blog"), ("حجز", "booking"),
    ("سلة", "cart"), ("محادثة", "chat"), ("جهة اتصال", "contact"),
    ("جهات الاتصال", "contacts"), ("نسخ", "copy"), ("حذف", "delete"),
    ("مستند", "document"), ("تحميل", "download"), ("مسودة", "draft"),
    ("بريد", "email"), ("بريد إلكتروني", "email"), ("ملف", "file"),
    ("ملفات", "files"), ("مجلد", "folder"), ("مجلدات", "folders"),
    ("صورة", "image"), ("صور", "images"), ("فاتورة", "invoice"),
    ("فواتير", "invoices"), ("رابط", "link"), ("قائمة", "list"),
    ("رسالة", "message"), ("رسايل", "messages"), ("ميكروفون", "microphone"),
    ("أموال", "money"), ("شبكة", "network"), ("ملاحظة", "note"),
    ("ملاحظات", "notes"), ("إشعار", "notification"), ("إشعارات", "notifications"),
    ("طلب", "order"), ("طلبات", "orders"), ("دفع", "payment"),
    ("صورة شخصية", "photo"), ("صور", "photos"), ("دبوس", "pin"),
    ("طباعة", "print"), ("ملف شخصي", "profile"), ("تقرير", "report"),
    ("تقارير", "reports"), ("حفظ", "save"), ("بحث", "search"),
    ("إرسال", "send"), ("مشاركة", "share"), ("توقيع", "signature"),
    ("رسالة قصيرة", "sms"), ("جدول", "table"), ("مهمة", "task"),
    ("مهام", "tasks"), ("نص", "text"), ("موضوع", "topic"),
    ("تحويل", "transfer"), ("فيديو", "video"), ("صوت", "voice"),
    ("واتساب", "whatsapp"), ("تليجرام", "telegram"), ("مفكرة", "notepad"),
    ("كروم", "chrome"), ("وورد", "word"), ("اكسل", "excel"),
]

_AR2EN: dict[str, str] = {}
_EN2AR: dict[str, str] = {}
for _ar, _en in PAIRS:
    _AR2EN.setdefault(normalize_ar(_ar), _en)
    _EN2AR.setdefault(_en.lower(), _ar)


def _strip_article(word: str) -> str:
    w = normalize_ar(word).strip()
    if len(w) > 3 and w.startswith("ال"):
        return w[2:]
    return w


def translate(word: str) -> list[str]:
    """The same word in the other language, or nothing. Never an invention."""
    if not word or not word.strip():
        return []
    out: list[str] = []
    bare = _strip_article(word)
    for key in (normalize_ar(word), bare):
        if key in _AR2EN:
            out.append(_AR2EN[key])
    low = word.strip().lower()
    for key in (low, low[:-1] if low.endswith("s") else ""):
        ar = _EN2AR.get(key)
        if not ar:
            continue
        out.append(ar)
        # the screen may carry the article and the question may not: search both,
        # because the index is token-based and "فاتورة" is not "الفاتورة" to it
        bare = ar[2:] if ar.startswith("ال") else ar
        out.extend([bare, ar, "ال" + bare])
    seen, uniq = set(), []
    for w in out:
        if w and w not in seen:
            seen.add(w)
            uniq.append(w)
    return uniq


def translate_terms(terms: list[str]) -> list[str]:
    """Every term it knows, translated, in one list."""
    out: list[str] = []
    for t in terms:
        for w in translate(t):
            if w not in out:
                out.append(w)
    return out


def knows(word: str) -> bool:
    return bool(translate(word))
