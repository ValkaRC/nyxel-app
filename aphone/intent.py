"""What the user meant, from the words he actually uses.

The model reads a task like "سيف الملف" and has to guess. This module does not
guess: it knows the Egyptian words for the handful of actions this program
performs, and it says plainly when it does not know or when the sentence says
two things at once.

Two jobs:

* give the correction rules a stable meaning to hang on ("save", not the exact
  sentence), so a rule learned on one screen holds on the next one;
* tell the planner when a sentence contains a negation, because "اقفل من غير ما
  تحفظ" must never be read as "save".
"""
from __future__ import annotations

from dataclasses import dataclass

from .match import normalize_label

# Every entry is a word or stem the user may say for that meaning. Normalised
# with the same folding as labels, so أ/ا and ة/ه meet.
LEXICON: dict[str, list[str]] = {
    "save": ["احفظ", "حفظ", "سيف", "سيفه", "خزن", "وفر", "save", "احفظه"],
    "send": ["ابعت", "ارسل", "ارسال", "بعت", "send", "ارسلها"],
    "dismiss": ["الغي", "الغاء", "اقفل", "قفل", "كنسل", "cancel", "close", "خروج", "اطلع"],
    "open": ["افتح", "فتح", "open", "شغل"],
    "delete": ["امسح", "مسح", "احذف", "حذف", "delete", "شيل"],
    "copy": ["انسخ", "نسخ", "copy", "كوبي"],
    "find": ["دور", "ابحث", "بحث", "search", "لاقي", "هات"],
    "write": ["اكتب", "كتب", "write", "سجل"],
    "print": ["اطبع", "طباعه", "print"],
}

# Words that turn the verb after them into "do not".
NEGATIONS = ["من غير ما", "من غير", "بدون", "بلاش", "مش عايز", "مات", "لا ", "لو سمحت مت"]

# Which label on screen answers which meaning, when the screen uses another word.
# Used to check a rule against the screen, not to choose for the model.
SCREEN_WORDS: dict[str, list[str]] = {
    "save": ["حفظ", "حفظ التغييرات", "حفظ باسم", "حفظ نسخة", "save"],
    "send": ["ارسال", "ابعت", "send", "ارسل"],
    "dismiss": ["الغاء", "اقفال", "خروج", "cancel", "close", "الغاء"],
    "open": ["فتح", "open"],
    "delete": ["مسح", "حذف", "delete"],
    "copy": ["نسخ", "copy"],
    "find": ["بحث", "find", "search"],
    "print": ["طباعه", "print"],
}


@dataclass
class Meaning:
    intent: str          # "save", "send", ... or "" when nothing was recognised
    word: str            # the word that carried it
    negated: bool        # the sentence says not to do it
    others: tuple = ()   # other meanings present in the sentence

    @property
    def clear(self) -> bool:
        """One meaning, not negated: safe to match a rule against."""
        return bool(self.intent) and not self.negated and not self.others

    def __str__(self) -> str:
        if not self.intent:
            return "مش فاهم المطلوب"
        tag = "من غير " if self.negated else ""
        extra = f" (وفي كمان: {', '.join(self.others)})" if self.others else ""
        return f"{tag}{self.intent}{extra}"


def _fold(text: str) -> str:
    return normalize_label(text)


def _word_matches(token: str, word: str) -> bool:
    """Does this token carry that verb? Egyptian glues prefixes and suffixes on."""
    if not token or not word:
        return False
    if token == word or token.startswith(word):
        return True
    # بسجل / تحفظ / هسجل / وابعت: one leading letter in front of the verb
    return len(token) > len(word) and (token[1:] == word or token[1:].startswith(word))


def read(task: str) -> Meaning:
    """The strongest meaning in the sentence, with negation and company."""
    folded = _fold(task)
    if not folded:
        return Meaning(intent="", word="", negated=False)
    tokens = folded.split()
    found: list[tuple[int, str, str, bool]] = []
    for i, tok in enumerate(tokens):
        for intent, words in LEXICON.items():
            for w in words:
                wf = _fold(w)
                if _word_matches(tok, wf):
                    before = " ".join(tokens[max(0, i - 3):i])
                    negated = any(_fold(n).strip() and _fold(n).strip() in before
                                  for n in NEGATIONS)
                    found.append((i, intent, w, negated))
    if not found:
        return Meaning(intent="", word="", negated=False)
    positive = [f for f in found if not f[3]]
    pool = positive or found
    pool.sort(key=lambda f: f[0])
    pos, intent, word, negated = pool[0]
    others = tuple(sorted({f[1] for f in pool[1:]} - {intent}))
    return Meaning(intent=intent, word=word, negated=negated, others=others)


def screen_words(intent: str) -> list[str]:
    return list(SCREEN_WORDS.get(intent, []))

def said_text(task: str) -> str:
    """The words to type or send, when the sentence carries them.

    "اكتب في المفكرة: عقد اجتماع الخميس" holds the text after the colon. Without
    this the loop taps the field and then has nothing to put in it, which is a
    real failure the lab caught: the model kept tapping the same field.
    """
    text = (task or "").strip()
    for sep in (":", "：", "="):
        if sep in text:
            tail = text.split(sep, 1)[1].strip()
            if tail:
                return tail[:300]
    # Spoken Arabic rarely uses a colon: "اكتب لأحمد إن الشغل خلص". The words to
    # write sit after a connector, and only when the sentence is a write/send.
    if read(text).intent in ("write", "send", "reply"):
        for mark in ("«", "\u201c", '"', "\u201d"):
            if mark in text:
                inside = text.split(mark, 1)[1].split({"«": "»", "\u201c": "\u201d",
                                                       '"': '"', "\u201d": "\u201c"}[mark], 1)[0]
                if inside.strip():
                    return inside.strip()[:300]
        for link in ("وقول له إن ", "وقول له ان ", "وقول له ", "قول له إن ", "قول له ان ",
                     "قول له ", "يقول له إن ", "يقول له ان ", "يقول له ", "بقول له ",
                     "إن ", "ان ", "أن "):
            if link in text:
                tail = text.split(link, 1)[1].strip(" .،!؟")
                if tail:
                    return tail[:300]
    return ""
