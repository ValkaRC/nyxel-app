"""Recipes as a bundle one person can hand to another, with the honest limits.

A bundle is one JSON file: the recipe, who says they wrote it, what it claims to
do, and a SHA-256 over the recipe's own content. That hash proves one thing and
one thing only: the file arrived exactly as it was packed. It does not prove who
wrote it, and anyone can pack a bundle and compute the same hash. So an imported
recipe is treated as text written by a stranger: it is checked for shape, it is
refused if it hides a dangerous step behind an innocent label, and even when it
is accepted, the replay still goes through the same safety layer as everything
else, with the same confirmation on the same screen.

What this module will not do: invent trust it does not have. There is no key,
no signature, no rating, no download from a server. A bundle gets to your machine
the way you got it, and the program tells you that in plain words.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from .recipes import Recipe, RecipeStep, Selector
from .safety import classify
from .schema import Action, Bounds, Element, Screen

BUNDLE_VERSION = 1
MAX_STEPS = 60
MAX_TEXT = 500
MAX_BYTES = 512 * 1024


class BundleError(Exception):
    """A bundle that must not be installed, with the reason in Arabic."""


def _canonical(recipe: Recipe) -> str:
    body = {"name": recipe.name, "task": recipe.task, "device": recipe.device,
            "expect": recipe.expect,
            "steps": [s.to_dict() for s in recipe.steps]}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(recipe: Recipe) -> str:
    """The fingerprint of a recipe's content: name, task and steps."""
    return hashlib.sha256(_canonical(recipe).encode("utf-8")).hexdigest()


def _danger(step: RecipeStep) -> tuple[str, str]:
    """Would this step, on its own, count as dangerous to the safety layer?"""
    sel = step.selector
    label = (sel.name if sel else "") or ""
    rid = (sel.automation_id if sel else "") or ""
    el = Element(idx=0, class_name=(sel.class_name if sel else ""), text=label,
                 resource_id=rid, clickable=step.action == "tap",
                 editable=step.action == "type", bounds=Bounds(0, 0, 1, 1))
    screen = Screen([el], width=10, height=10)
    act = Action(name=step.action, target=0 if sel else None, text=step.text,
                 label=label, reason=step.note or "")
    return classify(act, screen)


def bundle(recipe: Recipe, author: str, note: str = "") -> dict:
    """Pack a recipe for sending. `author` is a claim, and is stored as one."""
    return {"bundle_version": BUNDLE_VERSION,
            "packed_at": time.strftime("%Y-%m-%d %H:%M"),
            "author_claim": (author or "").strip()[:80],
            "note": (note or "").strip()[:300],
            "sha256": digest(recipe),
            "recipe": recipe.to_dict()}


def write(recipe: Recipe, path: str, author: str, note: str = "") -> str:
    data = bundle(recipe, author, note)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return path


def read(path: str, allow_dangerous: bool = False) -> tuple[Recipe, dict]:
    """Open a bundle. Returns the recipe and what was checked, or raises."""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise BundleError(f"مش لاقي الملف: {path}") from exc
    if size > MAX_BYTES:
        raise BundleError(f"الملف كبير أكتر من اللازم ({size} بايت)")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise BundleError("الملف مش مقروء، ممكن يكون ناقص أو مش JSON") from exc
    if not isinstance(data, dict):
        raise BundleError("الملف مش حزمة وصفات")
    if data.get("bundle_version") != BUNDLE_VERSION:
        raise BundleError(f"نسخة الحزمة {data.get('bundle_version')} مش مدعومة")
    raw = data.get("recipe")
    if not isinstance(raw, dict):
        raise BundleError("الحزمة مفيهاش وصفة")
    if raw.get("version") != Recipe(name="x").version:
        raise BundleError("الوصفة مكتوبة بنسخة تانية من البرنامج")
    try:
        recipe = Recipe(name=str(raw.get("name") or ""), task=str(raw.get("task") or ""),
                        device=str(raw.get("device") or ""),
                        steps=[RecipeStep.from_dict(s) for s in raw.get("steps") or []],
                        expect=str(raw.get("expect") or ""),
                        created=float(raw.get("created") or 0.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise BundleError("خطوات الوصفة مش سليمة") from exc

    if not recipe.name.strip():
        raise BundleError("الوصفة من غير اسم")
    if not recipe.steps:
        raise BundleError("الوصفة مفيهاش خطوات")
    if len(recipe.steps) > MAX_STEPS:
        raise BundleError(f"الوصفة فيها {len(recipe.steps)} خطوة، والحد {MAX_STEPS}")
    for i, step in enumerate(recipe.steps, 1):
        if not step.action:
            raise BundleError(f"الخطوة {i} من غير حركة")
        if len(step.text) > MAX_TEXT or len(step.note) > MAX_TEXT:
            raise BundleError(f"الخطوة {i} فيها كلام أطول من اللازم")
        if step.action not in ("tap", "type", "key", "scroll", "wait", "open"):
            raise BundleError(f"الخطوة {i} فيها حركة مش معروفة: {step.action}")

    said = str(data.get("sha256") or "")
    real = digest(recipe)
    if said != real:
        raise BundleError("البصمة مش مطابقة: الوصفة اتغيرت بعد ما اتحزمت")

    dangerous = []
    for i, step in enumerate(recipe.steps, 1):
        cat, word = _danger(step)
        if cat != "safe":
            dangerous.append({"step": i, "category": cat, "word": word,
                              "label": (step.selector.name if step.selector else "")})
    if dangerous and not allow_dangerous:
        names = ", ".join(f"{d['step']}:{d['category']}" for d in dangerous)
        raise BundleError(f"الوصفة فيها خطوات خطيرة ({names})، مش هثبتها من غير إذنك")

    report = {"author_claim": str(data.get("author_claim") or ""),
              "note": str(data.get("note") or ""),
              "packed_at": str(data.get("packed_at") or ""),
              "sha256": real, "hash_ok": True, "steps": len(recipe.steps),
              "dangerous": dangerous,
              "trust": ("مش متأكد مين كتبها: البصمة بتثبت إن الملف ما اتغيرش، "
                        "مش بتثبت مين عمله")}
    return recipe, report


def install(recipe: Recipe, folder: str) -> str:
    """Put a checked recipe in the local library, replacing an older same name."""
    os.makedirs(folder, exist_ok=True)
    safe_name = "".join(c for c in recipe.name if c not in '/\\:*?"<>|').strip() or "recipe"
    path = os.path.join(folder, f"{safe_name}.json")
    recipe.save(path)
    return path


def library(folder: str) -> list[dict]:
    """What is installed, read from the files themselves."""
    rows = []
    if not os.path.isdir(folder):
        return rows
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json"):
            continue
        try:
            r = Recipe.load(os.path.join(folder, name))
        except (OSError, ValueError, KeyError):
            rows.append({"file": name, "ok": False, "name": name, "steps": 0, "task": ""})
            continue
        rows.append({"file": name, "ok": True, "name": r.name, "steps": len(r.steps),
                     "task": r.task, "sha256": digest(r)})
    return rows
