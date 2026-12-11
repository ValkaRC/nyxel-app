"""Sorting and searching the user's files, safely.

Two rules decide everything here: nothing is ever deleted, and nothing is ever
overwritten. A sort is computed as a plan first, so it can be shown, approved or
thrown away before a single file moves.
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field

CATEGORIES: dict[str, tuple[str, ...]] = {
    "صور": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".tif", ".tiff", ".svg"),
    "فيديو": (".mp4", ".mov", ".mkv", ".avi", ".wmv", ".webm", ".m4v"),
    "صوت": (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"),
    "مستندات": (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".rtf",
                ".odt", ".csv", ".md"),
    "أرشيف": (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"),
    "برامج": (".exe", ".msi", ".apk", ".dmg", ".deb"),
    "أكواد": (".py", ".js", ".ts", ".json", ".html", ".css", ".java", ".c", ".cpp", ".cs"),
}

OTHER = "أخرى"


def category_of(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    for cat, exts in CATEGORIES.items():
        if ext in exts:
            return cat
    return OTHER


@dataclass
class Move:
    src: str
    dst: str
    reason: str


@dataclass
class SortPlan:
    root: str
    moves: list[Move] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.moves)

    def by_category(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for m in self.moves:
            cat = os.path.basename(os.path.dirname(m.dst))
            out[cat] = out.get(cat, 0) + 1
        return out


def _unique(path: str, taken: set[str]) -> str:
    """Never overwrite: name (2).ext, name (3).ext ..."""
    if path not in taken and not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while True:
        cand = f"{base} ({n}){ext}"
        if cand not in taken and not os.path.exists(cand):
            return cand
        n += 1


def plan_sort(root: str, recursive: bool = False, into_subfolders: bool = True,
              skip_hidden: bool = True) -> SortPlan:
    """Work out where each file would go. Touches nothing."""
    plan = SortPlan(root=root)
    if not os.path.isdir(root):
        return plan
    taken: set[str] = set()
    walker = os.walk(root) if recursive else [(root, [], os.listdir(root))]
    for dirpath, _dirs, files in walker:
        for name in sorted(files):
            src = os.path.join(dirpath, name)
            if not os.path.isfile(src):
                continue
            if skip_hidden and name.startswith("."):
                plan.skipped.append((src, "hidden"))
                continue
            cat = category_of(name)
            target_dir = os.path.join(root, cat) if into_subfolders else root
            if into_subfolders and os.path.abspath(dirpath) == os.path.abspath(target_dir):
                plan.skipped.append((src, "already sorted"))
                continue
            dst = _unique(os.path.join(target_dir, name), taken)
            taken.add(dst)
            plan.moves.append(Move(src=src, dst=dst, reason=f"{cat} · {os.path.splitext(name)[1] or 'بلا امتداد'}"))
    return plan


def apply_sort(plan: SortPlan, dry_run: bool = True) -> dict:
    """Move the files in the plan. dry_run reports without touching anything."""
    moved, failed = [], []
    if dry_run:
        return {"dry_run": True, "moved": [], "would_move": len(plan.moves),
                "preview": [(os.path.basename(m.src), os.path.relpath(m.dst, plan.root)) for m in plan.moves]}
    for m in plan.moves:
        try:
            os.makedirs(os.path.dirname(m.dst), exist_ok=True)
            shutil.move(m.src, m.dst)
            moved.append(m.dst)
        except OSError as exc:
            failed.append((m.src, str(exc)))
    return {"dry_run": False, "moved": moved, "failed": failed}


# ------------------------------------------------------------------- searching
_AR_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})


def normalize(text: str) -> str:
    """Make Arabic search forgiving: hamza forms, taa marbuta, diacritics."""
    text = _AR_DIACRITICS.sub("", text or "")
    return text.translate(_AR_FOLD).lower().strip()


@dataclass
class Hit:
    path: str
    name: str
    size: int
    where: str  # "name" or "content"
    line: str = ""


def search(root: str, query: str, content: bool = False, limit: int = 50,
           max_bytes: int = 2_000_000) -> list[Hit]:
    """Find files by name, and optionally by text inside them."""
    q = normalize(query)
    if not q:
        return []
    hits: list[Hit] = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if len(hits) >= limit:
                return hits
            path = os.path.join(dirpath, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if q in normalize(name):
                hits.append(Hit(path=path, name=name, size=size, where="name"))
                continue
            if not content or size > max_bytes:
                continue
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        if q in normalize(line):
                            hits.append(Hit(path=path, name=name, size=size,
                                            where="content", line=line.strip()[:160]))
                            break
            except OSError:
                continue
    return hits
