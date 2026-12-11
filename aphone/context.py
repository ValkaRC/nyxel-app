"""The tiny bit of screen a speech decoder needs, and nothing else.

When someone speaks a command with a word the noise ate, the decoder can fill the
gap from what is on the screen: "ابعت الفاتورة" said over a chat whose send button
and header carry those words is a different problem from the same clip with no
context at all.

So this exposes one small object, at command time:

    {"app": "WhatsApp", "labels": ["أحمد", "الفاتورة", "إرسال", ...]}

It is deliberately not the tree, not the pruned lines with their geometry, and not a
decision. It is the app and the words a person would see. The speech layer owns what
it does with them; this module only promises that the object is cheap, stable and
absent when the screen is unknown.

Nothing here decides anything, and nothing here is on the agent's decision path.
"""
from __future__ import annotations

import json

MAX_LABELS = 40
MAX_LABEL_CHARS = 60


def screen_context(screen) -> dict | None:
    """The app and the visible words, or None when there is no screen to speak of."""
    if screen is None:
        return None
    labels: list[str] = []
    seen: set[str] = set()
    for el in getattr(screen, "elements", []) or []:
        text = (getattr(el, "label", "") or "").strip()
        if not text:
            continue
        text = text[:MAX_LABEL_CHARS]
        if text in seen:
            continue
        seen.add(text)
        labels.append(text)
        if len(labels) >= MAX_LABELS:
            break
    app = (getattr(screen, "package", "") or getattr(screen, "activity", "") or "").strip()
    if not app and not labels:
        return None
    return {"app": app, "labels": labels}


def from_device(device) -> dict | None:
    """Read the screen and hand back the context, or None if the read fails.

    A failed read is not an error for the caller: a decoder with no context is a
    decoder that works on the audio alone, which is the state it was in before.
    """
    if device is None:
        return None
    try:
        return screen_context(device.screen())
    except Exception:
        return None


def as_json(ctx: dict | None) -> str:
    return json.dumps(ctx, ensure_ascii=False) if ctx is not None else ""
