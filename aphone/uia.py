"""Parse `uiautomator dump` XML into a Screen.

This is the only place that knows about Android's XML dialect, so the real
device and the simulator feed identical structures into the planner.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .schema import Bounds, Element, Screen

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def parse_bounds(raw: str) -> Bounds | None:
    m = _BOUNDS_RE.search(raw or "")
    if not m:
        return None
    x1, y1, x2, y2 = (int(g) for g in m.groups())
    return Bounds(x1, y1, x2, y2)


def _truthy(v: str | None) -> bool:
    return (v or "").lower() == "true"


def _is_interesting(el: Element) -> bool:
    if el.clickable or el.scrollable or el.editable:
        return True
    if el.label:
        return True
    return False


def _collect_text(node: ET.Element, out: list[str], limit: int = 3) -> None:
    t = (node.get("text", "") or node.get("content-desc", "")).strip()
    if t and t not in out and len(out) < limit:
        out.append(t)
    for ch in list(node):
        if len(out) < limit:
            _collect_text(ch, out, limit)


def parse_uiautomator_xml(xml_text: str, max_elements: int = 120) -> Screen:
    """Walk the hierarchy and index every node the model could care about.

    A chat row on a real phone is a clickable container with no text of its
    own; the name lives in a child TextView. Without enrichment the model sees
    `[6] btn` five times and cannot choose. So every clickable node with no
    text inherits a short label built from its descendants.
    """
    root = ET.fromstring(xml_text)
    elements: list[Element] = []
    width, height = 0, 0

    def walk(node: ET.Element, depth: int, covered: bool = False) -> None:
        nonlocal width, height
        bounds = parse_bounds(node.get("bounds", ""))
        cls = node.get("class", "")
        text = node.get("text", "") or ""
        desc = node.get("content-desc", "") or ""
        editable = "EditText" in cls or "edittext" in cls.lower()

        el = Element(
            idx=-1,
            class_name=cls,
            text=text,
            desc=desc,
            resource_id=node.get("resource-id", "") or "",
            package=node.get("package", "") or "",
            clickable=_truthy(node.get("clickable")),
            scrollable=_truthy(node.get("scrollable")),
            editable=editable,
            checked=_truthy(node.get("checked")),
            focused=_truthy(node.get("focused")),
            enabled=not node.get("enabled") == "false",
            selected=_truthy(node.get("selected")),
            bounds=bounds,
            depth=depth,
        )
        if depth == 1 and bounds:
            width, height = bounds.x2, bounds.y2

        uses_synth = False
        if el.clickable and not (text or desc):
            found: list[str] = []
            _collect_text(node, found)
            el.synth = " | ".join(found)
            uses_synth = True

        # A clickable row already speaks for its children; do not repeat them.
        if _is_interesting(el) and not covered and len(elements) < max_elements:
            el.idx = len(elements)
            elements.append(el)

        for child in list(node):
            walk(child, depth + 1, covered or uses_synth)

    walk(root, 0)
    return Screen(elements=elements, width=width, height=height, raw_xml=xml_text)


def screen_from_tree(tree: dict, max_elements: int = 120) -> Screen:
    """Adapter for the simulator's native node dicts (no XML round-trip needed).

    The simulator *also* emits real XML (see `sim/world.py:to_xml`) so the XML
    parser above is exercised on the demo path; this helper is used when the
    simulator renders and walks in one pass.
    """
    elements: list[Element] = []

    def walk(node: dict, depth: int) -> None:
        cls = node.get("class", "")
        text = node.get("text", "") or ""
        desc = node.get("desc", "") or ""
        b = node.get("bounds")
        bounds = Bounds(*b) if b else None
        el = Element(
            idx=-1,
            class_name=cls,
            text=text,
            desc=desc,
            resource_id=node.get("rid", ""),
            package=node.get("package", ""),
            clickable=bool(node.get("clickable")),
            scrollable=bool(node.get("scrollable")),
            editable="EditText" in cls,
            checked=bool(node.get("checked")),
            focused=bool(node.get("focused")),
            enabled=node.get("enabled", True),
            bounds=bounds,
            depth=depth,
        )
        uses_synth = False
        if el.clickable and not (text or desc):
            found: list[str] = []
            _collect_text(node, found)
            el.synth = " | ".join(found)
            uses_synth = True

        # A clickable row already speaks for its children; do not repeat them.
        if _is_interesting(el) and not covered and len(elements) < max_elements:
            el.idx = len(elements)
            elements.append(el)
        for child in node.get("children", []):
            walk(child, depth + 1)

    walk(tree, 0)
    return Screen(
        elements=elements,
        width=tree.get("width", 1080),
        height=tree.get("height", 2400),
        package=tree.get("package", ""),
    )
