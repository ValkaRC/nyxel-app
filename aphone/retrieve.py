"""Send the model the slice of the screen it needs, not the whole tree.

A real window can carry thousands of nodes: a mailbox, a chat list, a spreadsheet
with a hundred rows. Pasting all of that into a 2048-token prompt is both slower
and worse, because the one button the step needs is buried in noise.

So the whole tree is indexed here, locally, and the model is handed a small
slice: what the sentence points at, what is focused, what is clickable, the
dialog that is on top, and one line saying how much was left out. Everything is
still addressable by its original index, so an action chosen on the slice runs
against the real screen without a translation step.

Every choice carries its reason, so the log can say why a control was offered.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import intent as intent_mod
from .match import normalize_label
from .scene import modal_view
from .schema import Element, Screen

DEFAULT_BUDGET = 24        # elements offered to the model
CHROME_CLASSES = ("menubar", "toolbar", "statusbar", "titlebar", "scrollbar", "tabbar")
CHROME_TOP = 0.12          # anything this high is usually window furniture
DUPLICATE_KEEP = 3         # identical-looking rows kept before summarising


@dataclass
class Slice:
    screen: Screen
    picked: list[tuple[Element, str]] = field(default_factory=list)
    total_nodes: int = 0
    sent_nodes: int = 0
    omitted: int = 0
    note: str = ""

    @property
    def kept(self) -> int:
        return len(self.picked)


class TreeIndex:
    """The whole screen, indexed by the words in it, cheap to query."""

    def __init__(self, screen: Screen):
        self.screen = screen
        self.by_word: dict[str, list[int]] = {}
        self.by_id: dict[str, list[int]] = {}
        for i, el in enumerate(screen.elements):
            for word in set(normalize_label(el.label).split()):
                self.by_word.setdefault(word, []).append(i)
            if el.resource_id:
                self.by_id.setdefault(el.resource_id, []).append(i)

    def find_word(self, word: str) -> list[Element]:
        idx = self.by_word.get(normalize_label(word), [])
        return [self.screen.elements[i] for i in idx]

    def find_id(self, rid: str) -> list[Element]:
        return [self.screen.elements[i] for i in self.by_id.get(rid, [])]

    @property
    def size(self) -> int:
        return len(self.screen.elements)


def _is_chrome(el: Element, screen: Screen) -> bool:
    cls = (el.class_name or "").lower()
    if any(c in cls for c in CHROME_CLASSES):
        return True
    b = el.bounds
    if b is not None and screen.height:
        return (b.y2 or 0) <= CHROME_TOP * screen.height
    return False


def _score(el: Element, screen: Screen, wanted: set[str], focused_ids: set[int]) -> tuple[float, str]:
    """How much this node matters for the current step, and why."""
    score = 0.0
    why = []
    label = normalize_label(el.label)
    if el.idx in focused_ids:
        score += 6.0
        why.append("المكان اللي الكتابة فيه دلوقتي")
    if wanted and label:
        for w in wanted:
            if w and w in label:
                score += 5.0
                why.append(f"الجملة بتقول «{w}» والزرار ده مكتوب عليه «{el.label[:24]}»")
                break
    if el.clickable and label:
        score += 2.0
    if el.editable:
        score += 1.5
        if not label:
            score += 0.5
            why.append("خانة كتابة من غير اسم")
    if _is_chrome(el, screen):
        score -= 3.0
        why.append("شريط أدوات، مش جزء من المهمة")
    if not el.enabled:
        score -= 2.0
        why.append("مقفول")
    if el.checked:
        score += 0.3
    return score, "؛ ".join(why) or "متاح على الشاشة"


def slice_for(task: str, screen: Screen, budget: int = DEFAULT_BUDGET) -> Slice:
    """The part of this screen the step needs, with the reason for each part."""
    meaning = intent_mod.read(task)
    wanted = set()
    if meaning.intent:
        wanted |= {normalize_label(w) for w in intent_mod.screen_words(meaning.intent)}
        wanted.add(normalize_label(meaning.word))
    elems, modal_note = modal_view(screen)
    focused_ids = {e.idx for e in elems if e.editable and e.focused}

    scored = []
    for el in elems:
        s, why = _score(el, screen, wanted, focused_ids)
        scored.append((s, el, why))
    scored.sort(key=lambda t: (-t[0], t[1].idx))

    picked: list[tuple[Element, str]] = []
    seen_shapes: dict[str, int] = {}
    for s, el, why in scored:
        if len(picked) >= budget:
            break
        shape = normalize_label(el.label)[:30] or f"{el.class_name}:{el.resource_id}"
        seen_shapes[shape] = seen_shapes.get(shape, 0) + 1
        if seen_shapes[shape] > DUPLICATE_KEEP:
            continue
        picked.append((el, why))

    kept_idx = {el.idx for el, _ in picked}
    # a dialog must keep its dismiss control even under pressure
    if modal_note:
        for el in elems:
            if el.idx in kept_idx:
                continue
            if any(w in el.label for w in ("إلغاء", "موافق", "موافق", "Cancel", "OK")):
                picked.append((el, "زرار في نافذة مفتوحة فوق"))
                kept_idx.add(el.idx)

    sub = Screen([el for el, _ in picked], width=screen.width, height=screen.height)
    omitted = max(0, len(elems) - len(picked))
    note = ""
    if omitted:
        note = f"عرضت {len(picked)} من {len(elems)} عنصر على الشاشة، الباقي مش محتاجه للخطوة دي"
        if modal_note:
            note += f" (نافذة مفتوحة: {modal_note})"
    return Slice(screen=sub, picked=picked, total_nodes=len(elems),
                 sent_nodes=len(picked), omitted=omitted, note=note)


class RetrievingPlanner:
    """Wraps a planner: it sees the slice, the actions still point at the screen."""

    def __init__(self, inner, budget: int = DEFAULT_BUDGET):
        self.inner = inner
        self.budget = budget
        self.model_calls = getattr(inner, "model_calls", 0)
        self.calls = 0
        self.cfg = getattr(inner, "cfg", None)
        self.last_slice: Slice | None = None
        self.slices = 0

    def plan(self, task: str, screen: Screen, history: list, *args, **kwargs):
        self.calls += 1
        sl = slice_for(task, screen, self.budget)
        self.last_slice = sl
        self.slices += 1
        act = self.inner.plan(task, sl.screen, history, *args, **kwargs)
        self.model_calls = getattr(self.inner, "model_calls", self.model_calls)
        self.last_prompt = getattr(self.inner, "last_prompt", "")
        return act
