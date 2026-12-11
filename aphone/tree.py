"""Neutral tree -> Screen.

Both platforms end up here. Android produces it from uiautomator XML, Windows
from UI Automation. Keeping the enrichment rules in one place is what makes
"one brain, two executors" true rather than a slogan.
"""
from __future__ import annotations

from .schema import Bounds, Element, Screen


def build_screen(nodes: list[dict] | dict, width: int = 0, height: int = 0,
                 package: str = "", max_elements: int = 120,
                 app_version: str = "") -> Screen:
    """Index a neutral node tree into the numbered element list the model reads.

    A clickable container with no label of its own inherits a short label from
    its children; its children are then not listed separately. That is what
    turns five blank list rows into five named rows.
    """
    elements: list[Element] = []
    root = nodes if isinstance(nodes, dict) else {"children": nodes}

    def collect_labels(node: dict, out: list[str], limit: int = 3) -> None:
        label = (node.get("text") or node.get("desc") or "").strip()
        if label and label not in out and len(out) < limit:
            out.append(label)
        for ch in node.get("children", []):
            if len(out) < limit:
                collect_labels(ch, out, limit)

    def walk(node: dict, depth: int, covered: bool) -> None:
        b = node.get("bounds")
        bounds = Bounds(*b) if b else None
        el = Element(
            idx=-1,
            class_name=node.get("class", ""),
            text=node.get("text", "") or "",
            desc=node.get("desc", "") or "",
            resource_id=node.get("rid", "") or "",
            package=node.get("package", package) or package,
            clickable=bool(node.get("clickable")),
            scrollable=bool(node.get("scrollable")),
            editable=bool(node.get("editable")),
            checked=bool(node.get("checked")),
            focused=bool(node.get("focused")),
            enabled=node.get("enabled", True),
            bounds=bounds,
            depth=depth,
        )
        uses_synth = False
        if el.clickable and not (el.text or el.desc):
            found: list[str] = []
            collect_labels(node, found)
            el.synth = " | ".join(found)
            uses_synth = bool(el.synth)

        interesting = el.clickable or el.scrollable or el.editable or bool(el.label)
        if interesting and not covered and len(elements) < max_elements:
            el.idx = len(elements)
            elements.append(el)

        for ch in node.get("children", []):
            walk(ch, depth + 1, covered or uses_synth)

    walk(root, 0, False)
    if not width or not height:
        b = root.get("bounds")
        if b:
            width, height = b[2], b[3]
    return Screen(elements=elements, width=width, height=height, package=package,
                  app_version=app_version)
