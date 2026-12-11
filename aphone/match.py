"""Finding the same control again after the screen has changed.

The problem: a recipe or a cache remembers "the send button", and next time the
window is a different size, a row was inserted, the label got a badge, or the
app was translated. Coordinates are useless and an exact label match is brittle.

The method, in order of how much each fact is worth:
  * automation id, if it is unique on the screen (a stable, machine-assigned name)
  * the label, compared by character similarity, after Arabic folding
  * the role and class
  * position, expressed as a fraction of the window so a resize costs nothing
  * size, also as a fraction
Labels are weighted by how rare they are on this screen: "موافق" on a dialog with
three buttons says little, a unique automation id says almost everything. That is
the same idea as inverse document frequency, applied to a UI tree.

And it knows when it does not know: if the best candidate is not clearly ahead of
the runner-up, it refuses rather than picking one.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

from .schema import Element, Screen

_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_ARABIC_INDIC = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def normalize_label(text: str) -> str:
    """Fold Arabic, digits and whitespace so two spellings of one label meet."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text)
    s = _DIACRITICS.sub("", s).translate(_FOLD).translate(_ARABIC_INDIC)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def label_similarity(a: str, b: str) -> float:
    a, b = normalize_label(a), normalize_label(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()


def _fraction(el: Element, screen: Screen) -> tuple[float, float, float, float]:
    b = el.bounds
    w = max(1, screen.width)
    h = max(1, screen.height)
    cx = (b.x1 + b.x2) / 2.0 / w
    cy = (b.y1 + b.y2) / 2.0 / h
    return cx, cy, b.width / w, b.height / h


def _position_similarity(p: tuple[float, float, float, float],
                         q: tuple[float, float, float, float]) -> float:
    dx, dy = abs(p[0] - q[0]), abs(p[1] - q[1])
    dw, dh = abs(p[2] - q[2]), abs(p[3] - q[3])
    dist = (dx * dx + dy * dy) ** 0.5
    size = (dw * dw + dh * dh) ** 0.5
    return max(0.0, 1.0 - dist * 1.6) * 0.6 + max(0.0, 1.0 - size * 3.0) * 0.4


def rarity(screen: Screen) -> dict[str, float]:
    """How much a label is worth on this screen: unique labels count double."""
    counts: dict[str, int] = {}
    for el in screen.elements:
        key = normalize_label(el.label)
        if key:
            counts[key] = counts.get(key, 0) + 1
    n = max(1, len(screen.elements))
    return {k: 1.0 + (n / c) ** 0.5 for k, c in counts.items()}


class Target:
    """What a remembered control looks like, independent of where it sits."""

    def __init__(self, automation_id: str = "", label: str = "", class_name: str = "",
                 role: str = "", position: tuple[float, float, float, float] | None = None):
        self.automation_id = automation_id or ""
        self.label = label or ""
        self.class_name = class_name or ""
        self.role = role or ""
        self.position = position

    @classmethod
    def from_element(cls, el: Element, screen: Screen) -> "Target":
        return cls(automation_id=el.resource_id, label=el.label, class_name=el.class_name,
                   role=el.role, position=_fraction(el, screen))

    def to_dict(self) -> dict:
        return {"automation_id": self.automation_id, "label": self.label,
                "class_name": self.class_name, "role": self.role,
                "position": list(self.position) if self.position else None}

    @classmethod
    def from_dict(cls, d: dict) -> "Target":
        pos = d.get("position")
        return cls(automation_id=d.get("automation_id", ""), label=d.get("label", ""),
                   class_name=d.get("class_name", ""), role=d.get("role", ""),
                   position=tuple(pos) if pos else None)


def score(target: Target, el: Element, screen: Screen, rarity_map: dict[str, float] | None = None) -> float:
    """How much this element looks like the remembered one, from 0 to 1."""
    rarity_map = rarity_map if rarity_map is not None else rarity(screen)
    total_w = 0.0
    total = 0.0

    if target.automation_id:
        w = 3.0
        total_w += w
        total += w * (1.0 if el.resource_id == target.automation_id else 0.0)

    if target.label:
        w = rarity_map.get(normalize_label(target.label), 1.0) * 1.5
        total_w += w
        total += w * label_similarity(target.label, el.label)

    if target.role:
        total_w += 0.8
        total += 0.8 * (1.0 if el.role == target.role else 0.0)

    if target.class_name:
        total_w += 0.6
        total += 0.6 * (1.0 if el.class_name == target.class_name else 0.0)

    if target.position is not None and el.bounds is not None:
        total_w += 1.2
        total += 1.2 * _position_similarity(target.position, _fraction(el, screen))

    if total_w == 0:
        return 0.0
    return total / total_w


def find(target: Target, screen: Screen, floor: float = 0.55, margin: float = 0.08):
    """Best match, or None when the best is not clearly better than the rest."""
    rarity_map = rarity(screen)
    scored = sorted(((score(target, el, screen, rarity_map), el) for el in screen.elements),
                    key=lambda p: -p[0])
    if not scored or scored[0][0] < floor:
        return None, (scored[0][0] if scored else 0.0), "nothing on screen is close enough"
    best, runner = scored[0][0], (scored[1][0] if len(scored) > 1 else 0.0)
    if best - runner < margin:
        return None, best, f"ambiguous: {best:.2f} against {runner:.2f}"
    return scored[0][1], best, "ok"
