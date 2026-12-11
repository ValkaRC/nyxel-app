"""Proving a step landed, by reading the least of the screen that can prove it.

The agent never takes the model's word for it: after every action it looks at the
screen again. Done naively that is a full re-read of a tree that can hold
thousands of nodes, and it is the slowest part of the loop.

So each action declares a **witness** before it runs: the smallest thing that
would prove it worked. A tap on "حفظ" expects a control with that name to change
state or a new label to appear; typing expects the field to carry the text;
opening an app expects its window to be there. The check then reads until it
finds the witness and stops, instead of parsing the whole screen and then
searching it.

What is honestly not solved here: on Windows, reading *only* a subtree is a
capability of the UI Automation driver (per-element dumps), and this machine has
no Windows. The early-exit read below is real and measured; the narrower
subtree read is the next step and is untested.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .match import normalize_label
from .schema import Action, Screen


@dataclass
class Witness:
    """What would prove this step happened, and nothing more."""
    kind: str            # appeared / gone / text / focused / changed
    needle: str = ""     # the label or text to look for, normalised
    where: str = ""      # the control this witness is about
    raw: str = ""        # the label as it was on screen
    rect: tuple | None = None   # (x1, y1, x2, y2) the change has to happen inside

    def describe(self) -> str:
        words = {"appeared": "ظهر", "gone": "اختفى", "text": "النص اتكتب",
                 "focused": "الخانة اتفتحت", "changed": "الحاجة اتغيرت"}
        return f"{words.get(self.kind, self.kind)}: «{self.raw or self.needle}»"


def _labels(screen: Screen) -> set[str]:
    return {normalize_label(e.label or e.resource_id) for e in screen.elements if e.label or e.resource_id}


def witness_for(action: Action, before: Screen) -> Witness:
    """What should be true after this action, said before it runs."""
    if action.name == "type":
        return Witness(kind="text", needle=normalize_label(action.text or ""),
                       where="", raw=(action.text or "")[:40])
    if action.name == "tap":
        el = before.get(action.target) if action.target is not None else None
        label = (el.label if el is not None else "") or action.label or ""
        # a button that opens something: a label that was not there should appear;
        # a checkbox or tab: the control itself changes. The cheap check accepts
        # either, and asks for no more than that.
        rect = None
        if el is not None and el.bounds is not None:
            rect = (el.bounds.x1, el.bounds.y1, el.bounds.x2, el.bounds.y2)
        return Witness(kind="changed", needle=normalize_label(label), where=label, raw=label,
                       rect=rect)
    if action.name == "open":
        return Witness(kind="appeared", needle=normalize_label(action.text or action.label or ""),
                       raw=(action.text or action.label or "")[:40])
    if action.name == "key":
        return Witness(kind="changed", needle="", raw=action.text or action.name)
    return Witness(kind="changed", needle="", raw=action.name)


def _inside(el, rect: tuple) -> bool:
    b = el.bounds
    if b is None:
        return False
    x1, y1, x2, y2 = rect
    return not (b.x2 <= x1 or b.x1 >= x2 or b.y2 <= y1 or b.y1 >= y2)


def _labels_in(screen: Screen, rect: tuple | None = None) -> set[str]:
    return {normalize_label(e.label or e.resource_id) for e in screen.elements
            if (e.label or e.resource_id) and (rect is None or _inside(e, rect))}


def attribute(before: Screen, after: Screen, rect: tuple | None,
              target: str = "") -> tuple[str, str]:
    """Can this change be attributed to our action, or did something else move?

    A whole-tree diff cannot tell a successful tap from a background refresh: a new
    message arriving puts a new label on the list too, and the old check called that a
    success and wrote it to the history. So the change has to happen where the action
    was, and the rest of the screen is the control:

    - the tapped control changed state, or a label inside its region changed -> `landed`
    - the page was replaced (a new window, or most labels are new) -> `landed`: that is
      navigation, and a refresh does not replace a page
    - only things outside the region changed -> `elsewhere`: unproven, not a success
    - nothing changed -> `same`
    """
    if (before.package or "") != (after.package or ""):
        return "landed", "الشاشة بقت في برنامج تاني"
    was_all, now_all = _labels_in(before), _labels_in(after)
    if not was_all and not now_all:
        return "same", "الشاشة فاضية قبل وبعد"
    new_all = now_all - was_all
    if rect is not None:
        if target and normalize_label(target) in {normalize_label(e.label or "") for e in after.elements}:
            el = next((e for e in after.elements if normalize_label(e.label or "") == normalize_label(target)), None)
            if el is not None and (el.checked or el.selected or el.focused):
                return "landed", "«" + target + "» اتغيرت حالته"
        inside = _labels_in(after, rect) - _labels_in(before, rect)
        if inside:
            return "landed", "«" + sorted(inside)[0] + "» ظهر مكان الضغطة"
    # navigation: most of the page that was there is gone, or most of what is there is
    # new. A refresh adds or replaces a row inside a page that otherwise stays; a page
    # change takes the page with it. The limit of the rule, stated: a list that
    # re-renders completely looks like a page change, and would read as landed.
    gone = len(was_all - now_all)
    if gone >= max(1, 0.6 * len(was_all)) or len(new_all) >= max(1, 0.6 * len(was_all)):
        return "landed", "الصفحة اتغيرت"
    if new_all:
        return "elsewhere", "حاجة اتغيرت، بس مش مكان الضغطة"
    if len(after.elements) != len(before.elements):
        return "elsewhere", "عدد العناصر اتغير، ومكانش في مكان الضغطة"
    return "same", "الشاشة زي ما هي"


def check(witness: Witness, before: Screen, after: Screen, budget: int | None = None
          ) -> tuple[bool, str, int]:
    """Did it land? Returns (ok, why, nodes examined).

    The read stops at the first node that settles the question, so `nodes
    examined` is what this check actually cost, not the size of the screen.
    """
    t0 = time.perf_counter()
    examined = 0
    cap = budget if budget is not None else len(after.elements)
    if witness.kind == "text":
        for el in after.elements:
            if examined >= cap:
                break
            examined += 1
            if el.editable and witness.needle and witness.needle in normalize_label(el.text):
                return True, "النص بقى في الخانة", examined
        return False, "النص مش في الخانة", examined
    if witness.kind == "appeared":
        for el in after.elements:
            if examined >= cap:
                break
            examined += 1
            if witness.needle and witness.needle in normalize_label(el.label or el.resource_id):
                return True, f"«{witness.raw}» ظهر", examined
        return False, f"«{witness.raw}» مظهرش", examined
    if witness.kind == "gone":
        for el in after.elements:
            if examined >= cap:
                break
            examined += 1
            if witness.needle and witness.needle == normalize_label(el.label or el.resource_id):
                return False, f"«{witness.raw}» لسه موجود", examined
        return True, f"«{witness.raw}» اختفى", examined
    if witness.kind == "focused":
        for el in after.elements:
            if examined >= cap:
                break
            examined += 1
            if el.focused:
                return True, "في حاجة مفتوحة", examined
        return False, "مفيش حاجة مفتوحة", examined
    # "changed": the change has to be where the action was, or the page has to have
    # been replaced. A refresh somewhere else is not proof that the tap worked.
    if witness.kind == "changed" and witness.rect is not None:
        verdict, why = attribute(before, after, witness.rect, witness.needle)
        if verdict == "landed":
            return True, why, min(len(after.elements), cap)
        return False, why, min(len(after.elements), cap)
    # "changed": something new appeared, or the control we pressed moved state.
    # Both are proofs; neither asks for more than the first node that shows it.
    was = _labels(before)
    for el in after.elements:
        if examined >= cap:
            break
        examined += 1
        lab = normalize_label(el.label or el.resource_id)
        if not lab:
            continue
        if witness.needle and lab == witness.needle:
            if lab not in was or el.checked or el.selected or el.focused:
                return True, f"«{witness.raw}» اتغيرت حالته", examined
            continue
        if lab not in was:
            return True, f"«{lab}» جديد على الشاشة", examined
    if len(after.elements) != len(before.elements):
        return True, "الشاشة اتغيرت", examined
    return False, "الشاشة زي ما هي", examined


def cheap_cost(screen: Screen, witness: Witness, budget: int | None = None) -> dict:
    """What the check would cost on a screen that already satisfies the witness."""
    before = Screen([], width=screen.width, height=screen.height, package=screen.package)
    t0 = time.perf_counter()
    ok, why, examined = check(witness, before, screen, budget=budget)
    ms = (time.perf_counter() - t0) * 1000
    return {"ok": ok, "why": why, "nodes_examined": examined,
            "nodes_on_screen": len(screen.elements), "ms": round(ms, 3)}
