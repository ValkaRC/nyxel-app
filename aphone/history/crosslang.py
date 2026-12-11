"""Two answers about crossing languages, kept apart because they are not the same question.

1. **Does the search cross the line?** One Arabic row in a store, asked for in
   English, with no model involved. The lexicon carries the common nouns, so this
   is deterministic, and it is the part the product depends on.
2. **What does the model add?** The same words each way, through the model, with
   the words it produced kept in the answer. Measured on 2026-12-10 with Qwen3-1.7B:
   "invoice" became "فاتورة" (right) and "الفاتورة" became nothing at all (no
   translation). So the model is a bonus, never the mechanism.

Keeping this out of the selftest means it can be tested without a model, a Windows
window or a zip file, and the selftest stays a thin caller.
"""
from __future__ import annotations

import os
import tempfile
import time

from . import lexicon
from .query import interpret
from .store import Store

ENGLISH_QUESTION = "when did I send the invoice"
ARABIC_QUESTION = "امتى بعتت الفاتورة لأحمد"
ENGLISH_WORDS = "when did I send the invoice to Ahmed"


def _has_arabic(words) -> bool:
    return any(any("\u0600" <= ch <= "\u06FF" for ch in w) for w in words)


def _has_latin(words) -> bool:
    return any(any("a" <= ch.lower() <= "z" for ch in w) for w in words)


def search_reading(store: Store | None = None) -> dict:
    """Does the search find an Arabic row from an English question, with no model?"""
    work = ""
    if store is None:
        work = tempfile.mkdtemp(prefix="nyxel-xl-")
        store = Store(os.path.join(work, "h.db"))
        store.add_event(ts=time.time(), app="WhatsApp", action="type", target="إرسال",
                        arg="الفاتورة", outcome="typed", ok=True,
                        tree_text='0 btn "إرسال"\n1 text "الفاتورة"')
    from .query import answer
    found = answer(store, ENGLISH_QUESTION)
    out = {"ok": bool(found.found),
           "detail": {"asked": ENGLISH_QUESTION,
                      "row_found": bool(found.found),
                      "row": (found.rows[0]["arg"] if found.found else ""),
                      "lexicon": lexicon.translate_terms(["invoice", "report"]),
                      "needs_model": False},
           "note": "" if found.found else
                   "the lexicon did not carry the word; the search stays one-language"}
    if work:
        store.close()
    return out


def model_reading(ask) -> dict:
    """What the model does with the words, each way. A reading, not a gate."""
    t0 = time.time()
    detail: dict = {}
    en = interpret(ENGLISH_WORDS, call=ask)
    ar = interpret(ARABIC_QUESTION, call=ask)
    detail["en_terms"], detail["en_alt"] = en.terms, en.alt_terms
    detail["en_ok"] = bool(en.alt_terms) and _has_arabic(en.alt_terms)
    detail["ar_terms"], detail["ar_alt"] = ar.terms, ar.alt_terms
    detail["ar_ok"] = bool(ar.alt_terms) and _has_latin(ar.alt_terms)
    detail["seconds"] = round(time.time() - t0, 1)
    return {"ok": None, "detail": detail,
            "note": "a reading, not a gate: the search uses the lexicon, and this says "
                    "what the model adds"}


def reading(ask=None) -> dict:
    out = {"search": search_reading()}
    out["model"] = (model_reading(ask) if ask is not None
                    else {"ok": None, "note": "no model on this machine, so nothing to measure"})
    return out
