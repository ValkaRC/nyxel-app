"""Show the plan before anything runs, and let a step be corrected in place.

A sentence can hold more than one job: "افتح المفكرة واكتب فيها عقد اجتماع
الخميس وبعدين احفظه". This module splits that into steps, says for each step
whether it will be done by a command or on the screen, and prints the whole thing
in plain Arabic before a single click happens.

The user can then correct a step by number. The corrected step is what runs, and
when a screen is open the correction is handed to the same store the agent learns
from, so the next run starts better than this one. What was learned is printed,
because a lesson nobody can see is a lesson nobody can trust.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import apps
from . import intent as intent_mod
from .match import normalize_label

# Words that join two jobs in Egyptian Arabic.
CONNECTORS = ("وبعدين", "بعد كده", "بعدها", "بعدين", "ثم", "وكمان", "و")


@dataclass
class Step:
    number: int
    text: str
    intent: str
    kind: str                 # "command" or "screen"
    why: str
    corrected: bool = False
    said: str = ""
    rule: str = ""            # the user's words behind a learned rule for this step
    rule_checked: bool = False  # True when the rule was checked against a real screen

    def to_json(self) -> dict:
        return {"number": self.number, "text": self.text, "intent": self.intent,
                "kind": self.kind, "why": self.why, "corrected": self.corrected,
                "rule": self.rule}


@dataclass
class Plan:
    task: str
    steps: list = field(default_factory=list)
    learned: list = field(default_factory=list)

    @property
    def by_command(self) -> int:
        return sum(1 for s in self.steps if s.kind == "command")

    def to_json(self) -> dict:
        return {"task": self.task, "steps": [s.to_json() for s in self.steps],
                "by_command": self.by_command, "by_screen": len(self.steps) - self.by_command,
                "learned": list(self.learned)}


def _verb_at_start(chunk: str) -> bool:
    return bool(intent_mod.read(chunk).intent)


SINGLE_CONNECTORS = ("وبعدين", "بعدين", "ثم", "وكمان", "و")
PHRASE_CONNECTORS = ("بعد كده", "بعدها", "و بعدين")


def split(task: str) -> list[str]:
    """Cut a compound sentence into one job per step, and only at real joints.

    Egyptian Arabic glues the conjunction to the next word: "واكتب", "وابعت".
    A joint counts only when the word after it starts a verb we know, so
    "احفظ الملف والسجل" stays one job and "احفظ الملف وابعته" becomes two.
    """
    text = (task or "").strip()
    if not text:
        return []
    for phrase in PHRASE_CONNECTORS:
        text = text.replace(f" {phrase} ", " وبعدين ")
    words = text.split()
    chunks: list[list[str]] = [[]]
    for i, word in enumerate(words):
        boundary = False
        if i > 0:
            bare = word
            if word in SINGLE_CONNECTORS:
                boundary = True
                bare = ""
            elif word.startswith("و") and len(word) > 2:
                rest = word[1:]
                if _verb_at_start(rest):
                    boundary = True
                    bare = rest
            elif word.startswith("و") and len(word) > 2 and word[1:] in SINGLE_CONNECTORS:
                boundary = True
                bare = ""
        if boundary:
            chunks.append([])
            if bare:
                chunks[-1].append(bare)
            continue
        chunks[-1].append(word)
    out = [" ".join(c).strip(" ،.") for c in chunks if c]
    # a joint that left a fragment with no verb is not a real joint: glue it back
    if len(out) > 1:
        merged: list[str] = [out[0]]
        for piece in out[1:]:
            if _verb_at_start(piece):
                merged.append(piece)
            else:
                merged[-1] = f"{merged[-1]} و{piece}"
        out = merged
    return out


def make(task: str, hint: str = "", store=None, screen=None) -> Plan:
    """The plan for this sentence: what will happen, in order, and how.

    When a correction store is passed, a step the user already taught is shown
    as taught, so the preview tells the truth about what will happen.
    """
    steps = []
    for i, chunk in enumerate(split(task), 1):
        res = apps.resolve(chunk, hint)
        meaning = intent_mod.read(chunk)
        step = Step(number=i, text=chunk, intent=meaning.intent or "؟",
                    kind=res.kind, why=res.why)
        if store is not None:
            rule = store.preview(chunk, screen)
            if rule is not None:
                step.rule = rule.said
                step.rule_checked = screen is not None
        steps.append(step)
    if not steps:
        steps = [Step(number=1, text=task, intent="؟", kind="screen",
                      why="الجملة فاضية، محتاج أعرف عايز إيه")]
    return Plan(task=task, steps=steps)


def render(plan: Plan) -> str:
    """The preview, in the words the user speaks."""
    lines = [f"الخطة ({len(plan.steps)} خطوة):"]
    for s in plan.steps:
        how = "بأمر مباشر" if s.kind == "command" else "على الشاشة"
        mark = " (معدّلة)" if s.corrected else ""
        lines.append(f"  {s.number}. {s.text} — {how}{mark}")
        if s.rule:
            when = "هتتعمل" if s.rule_checked else "عندي قاعدة لده"
            lines.append(f"     {when} من قاعدة اتعلمتها منك: «{s.rule}»")
        if s.why:
            lines.append(f"     ليه: {s.why}")
    if plan.learned:
        lines.append("اتعلمت منك:")
        for item in plan.learned:
            lines.append(f"  - {item}")
    return "\n".join(lines)


def correct(plan: Plan, number: int, new_text: str, store=None, screen=None) -> dict:
    """Rewrite one step. Returns what changed and what was learned."""
    if not (1 <= number <= len(plan.steps)):
        return {"ok": False, "reason": "مفيش خطوة بالرقم ده"}
    step = plan.steps[number - 1]
    old = step.text
    step.said = old
    step.text = new_text.strip()
    step.corrected = True
    meaning = intent_mod.read(step.text)
    step.intent = meaning.intent or "؟"
    res = apps.resolve(step.text)
    step.kind = res.kind
    step.why = res.why

    learned = []
    if store is not None and screen is not None and meaning.intent:
        from .schema import Action
        target = _match_control(meaning.intent, step.text, screen)
        if target is not None:
            rule = store.teach(step.text, number - 1, screen,
                               Action(name="tap", target=target), new_text)
            if rule is not None:
                learned.append(f"«{new_text}» بقت قاعدة (ثقة {rule.confidence})")
    plan.learned.extend(learned)
    return {"ok": True, "old": old, "new": step.text, "learned": learned,
            "kind": step.kind}


def _match_control(intent_name: str, text: str, screen) -> int | None:
    """The control on this screen that the corrected words point at."""
    from .match import Target, find
    words = [w for w in intent_mod.screen_words(intent_name)]
    for w in words:
        el, score, _ = find(Target(label=w), screen)
        if el is not None and score >= 0.62:
            return el.idx
    for el in screen.elements:
        if el.clickable and normalize_label(el.label) and normalize_label(el.label) in normalize_label(text):
            return el.idx
    return None
