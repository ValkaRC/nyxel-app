"""Done has to be proven from the screen, not asserted by the model.

An agent that says "done" when the message is still unsent is worse than one
that admits it is stuck, so every completion claim is checked against what the
accessibility tree actually shows.
"""
from __future__ import annotations

from dataclasses import dataclass

from .schema import Screen


def _norm(s: str) -> str:
    return " ".join((s or "").split())


@dataclass
class SendMessageGoal:
    """A message to `contact`, whose body is `message`."""

    contact: str
    message: str

    def check(self, screen: Screen) -> tuple[bool, str]:
        texts = [e.text for e in screen.elements if e.text]
        joined = _norm(" ".join(texts))
        body = _norm(self.message)
        contact_shown = _norm(self.contact) in joined
        body_shown = body in joined

        # A sent message leaves the input empty; an unsent one is still in it.
        typed = [e for e in screen.elements if e.editable and e.text.strip()]
        still_typing = any(body in _norm(e.text) for e in typed)

        if body_shown and not still_typing and contact_shown:
            return True, "the message is in the conversation and the input is empty"
        if not contact_shown:
            return False, f'the conversation with "{self.contact}" is not open'
        if still_typing:
            return False, "the message is still sitting in the input field, unsent"
        return False, "the message does not appear in the conversation yet"


@dataclass
class ContainsTextGoal:
    """A text field or document must contain `text`."""

    text: str

    def check(self, screen: Screen) -> tuple[bool, str]:
        want = _norm(self.text)
        for e in screen.elements:
            if _norm(e.text).find(want) >= 0 and want:
                return True, "the text is present on screen"
        return False, "the text is not on screen yet"


def from_task(task: str, message: str = "", contact: str = "") -> object | None:
    """The proof this task asks for, or None when nothing on screen can prove it.

    One place decides this. The CLI and the benches both ask here, so "done" is
    proved the same way everywhere - and a task with no provable end says so
    instead of printing a verification it never made.
    """
    if message and contact:
        return SendMessageGoal(contact, message)
    if message:
        return ContainsTextGoal(message)
    from .intent import said_text
    words = said_text(task)
    if words:
        return ContainsTextGoal(words)
    return None
