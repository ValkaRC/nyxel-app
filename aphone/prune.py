"""The tree, cut down to what a decision needs.

A raw Android or Windows tree is 300-800 nodes, most of them layout wrappers,
decorations and things nobody can tap. Handing that to a model costs prefill time
and hides the two or three nodes that matter.

This module turns a Screen into at most `MAX_LINES` indexed lines of the shape

    7 button "الإعدادات" @720,140 180x44

Rules, in order:
- drop anything invisible or with no area
- drop the package prefix from resource ids (com.whatsapp:id/send -> send)
- merge a node whose only child is itself a control (a wrapper is not a choice)
- drop containers that have no text, no id and no clickable descendants
- cap at MAX_LINES, keeping the most useful (clickable, editable, labelled) first

Everything here is deterministic: same tree in, same lines out. The number this
saves is measured in `tests/run_tests.py::test_tree_pruning`, not asserted here.
"""
from __future__ import annotations

from dataclasses import dataclass

from .schema import Element, Screen

MAX_LINES = 40
MIN_LINES = 1


@dataclass
class Line:
    idx: int
    role: str
    label: str
    xy: tuple[int, int]
    size: tuple[int, int]
    clickable: bool = False
    editable: bool = False
    checked: bool = False
    resource: str = ""

    def render(self, coords: bool = False) -> str:
        """One line, the shortest form that still says what the control is.

        Coordinates are kept out by default: the model aims with the index, and
        a position it does not need is tokens spent for nothing. `coords=True`
        for a human reading the log.
        """
        bits = [str(self.idx), self.role]
        if self.label:
            bits.append(f'"{self.label}"')
        if self.resource:
            bits.append(f"#{self.resource}")
        if coords:
            bits.append(f"@{self.xy[0]},{self.xy[1]} {self.size[0]}x{self.size[1]}")
        if self.clickable:
            bits.append("tap")
        if self.editable:
            bits.append("type")
        if self.checked:
            bits.append("on")
        return " ".join(bits)

    def to_dict(self) -> dict:
        return {"idx": self.idx, "role": self.role, "label": self.label,
                "xy": list(self.xy), "size": list(self.size),
                "clickable": self.clickable, "editable": self.editable,
                "checked": self.checked, "resource": self.resource}


def _area(el: Element) -> int:
    b = el.bounds
    return max(0, b.x2 - b.x1) * max(0, b.y2 - b.y1)


def _visible(el: Element) -> bool:
    # The tree already drops invisible nodes on most platforms; this is the belt
    # for the ones that leave a 0x0 or a 1x1 marker behind.
    return _area(el) >= 64


def _strip_package(resource: str) -> str:
    if not resource:
        return ""
    if "/" in resource:
        resource = resource.rsplit("/", 1)[1]
    if ":" in resource:
        resource = resource.rsplit(":", 1)[1]
    return resource.strip()


def _useful(el: Element) -> bool:
    return bool(el.label or el.resource_id or el.clickable or el.editable
                or el.checked or el.scrollable)


def _score(el: Element) -> tuple:
    """Most useful first when the cap bites: tappable, editable, labelled, big."""
    return (int(el.clickable) * 3 + int(el.editable) * 3 + int(bool(el.label)) * 2
            + int(bool(el.resource_id)) + int(el.checked), _area(el))


def _inside(inner: Element, outer: Element) -> bool:
    a, b = inner.bounds, outer.bounds
    return a.x1 >= b.x1 and a.y1 >= b.y1 and a.x2 <= b.x2 and a.y2 <= b.y2


def _shadowed(el: Element, containers: list[Element]) -> bool:
    """A text node whose words are already on a tappable container around it.

    `parse_uiautomator_xml` gives a clickable row the text of its children,
    because on a real phone the row is what you tap. Listing the child again
    spends a line saying the same thing twice, and on a long list those repeats
    are what push the real controls past the cap.
    """
    if el.clickable or el.editable or not el.label:
        return False
    return any(c.label == el.label and _inside(el, c)
               and (not el.resource_id or el.resource_id == c.resource_id)
               for c in containers)


def prune(screen: Screen, max_lines: int = MAX_LINES) -> list[Line]:
    """The screen as at most `max_lines` indexed lines."""
    containers = [e for e in screen.elements
                  if e.clickable and e.label and _visible(e)]
    kept: list[Element] = []
    for el in screen.elements:
        if not _visible(el):
            continue
        if not _useful(el):
            continue
        if _shadowed(el, containers):
            continue
        kept.append(el)

    if len(kept) > max_lines:
        # keep the decisions, drop the decoration
        ranked = sorted(kept, key=_score, reverse=True)[:max_lines]
        order = {id(el): i for i, el in enumerate(kept)}
        kept = sorted(ranked, key=lambda el: order[id(el)])

    lines: list[Line] = []
    for el in kept:
        b = el.bounds
        # The index stays the element's own: the model's target is this number,
        # and a pruned list that renumbers would tap the wrong control.
        lines.append(Line(idx=el.idx, role=(el.role or el.class_name or "node"),
                          label=(el.label or "").strip()[:60],
                          xy=(b.x1, b.y1), size=(b.x2 - b.x1, b.y2 - b.y1),
                          clickable=el.clickable, editable=el.editable,
                          checked=el.checked, resource=_strip_package(el.resource_id)))
    return lines


def render_lines(lines: list[Line]) -> str:
    return "\n".join(line.render() for line in lines)


def token_estimate(lines: list[Line]) -> int:
    """Rough tokens: a line of this shape costs ~8-14 tokens in a model's prompt.

    Counted from characters, which is the conservative direction for Arabic.
    """
    chars = sum(len(line.render()) for line in lines)
    return max(1, round(chars / 3))


def summary(screen: Screen, max_lines: int = MAX_LINES) -> dict:
    lines = prune(screen, max_lines=max_lines)
    return {"nodes_in": len(screen.elements), "lines_out": len(lines),
            "tokens": token_estimate(lines), "text": render_lines(lines),
            "lines": [line.to_dict() for line in lines]}


def index_of(lines: list[Line], idx: int) -> Line | None:
    return lines[idx] if 0 <= idx < len(lines) else None
