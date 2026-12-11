"""Arabic text shaping, when the Pillow build can do it.

HarfBuzz comes with libraqm. Pillow's manylinux wheels ship it; the Windows
wheel on GitHub's runners does not, and passing direction="rtl" there raises
KeyError instead of drawing. A renderer that dies on the user's machine because
a wheel lacks a library is a defect, so every call site asks here first.

Without raqm the text still draws, in logical order: readable, not shaped.
`shaped()` reports which of the two you are getting, so the program can say so.
"""
from __future__ import annotations

_CACHE: bool | None = None


def has_raqm() -> bool:
    global _CACHE
    if _CACHE is None:
        try:
            from PIL import features
            _CACHE = bool(features.check("raqm"))
        except Exception:
            _CACHE = False
    return _CACHE


def is_rtl(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06FF" for ch in (text or ""))


def rtl_kwargs(text: str = "") -> dict:
    """The kwargs to pass to Pillow for this string, or nothing if it cannot."""
    if text and is_rtl(text) and has_raqm():
        return {"direction": "rtl", "language": "ar"}
    return {}


def shaped() -> str:
    return "raqm" if has_raqm() else "logical order (no raqm in this Pillow build)"
