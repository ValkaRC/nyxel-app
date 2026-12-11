"""The end-of-day report: what actually happened, from the log and nothing else."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class DayReport:
    day: str
    runs: int = 0
    succeeded: int = 0
    failed: int = 0
    refused: int = 0
    steps: int = 0
    jobs: int = 0
    files_sorted: int = 0
    first_at: str = ""
    last_at: str = ""
    failures: list[str] = field(default_factory=list)
    refusals: list[str] = field(default_factory=list)

    @property
    def quiet(self) -> bool:
        return self.runs == 0 and self.jobs == 0 and self.files_sorted == 0 and self.steps == 0

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d["quiet"] = self.quiet
        return d


def _day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def build_report(records: list[dict], day: str | None = None) -> DayReport:
    day = day or date.today().strftime("%Y-%m-%d")
    rep = DayReport(day=day)
    stamps: list[float] = []
    for r in records:
        ts = r.get("ts")
        if not isinstance(ts, (int, float)) or _day_of(ts) != day:
            continue
        stamps.append(float(ts))
        ev = r.get("event", "")
        if ev == "run_start":
            rep.runs += 1
        elif ev == "run_end":
            if r.get("success"):
                rep.succeeded += 1
            else:
                rep.failed += 1
                rep.failures.append(str(r.get("reason", "فشل")))
        elif ev == "step":
            rep.steps += 1
            if str(r.get("note", "")).startswith("stopped:"):
                rep.refused += 1
                rep.refusals.append(f"{r.get('action', '')} — {r.get('note', '')}")
        elif ev == "job_run":
            rep.jobs += 1
        elif ev == "files_sorted":
            rep.files_sorted += int(r.get("moved", 0) or 0)
    if stamps:
        rep.first_at = datetime.fromtimestamp(min(stamps)).strftime("%H:%M")
        rep.last_at = datetime.fromtimestamp(max(stamps)).strftime("%H:%M")
    return rep


def render_arabic(rep: DayReport) -> str:
    if rep.quiet:
        return (f"تقرير يوم {rep.day}\n"
                "مفيش أي نشاط مسجل في اليوم ده. البرنامج ماشتغلش ولا مرة.")
    lines = [f"تقرير يوم {rep.day}", ""]
    lines.append(f"مهام اشتغلت: {rep.runs} — نجحت {rep.succeeded}، فشلت {rep.failed}")
    if rep.steps:
        lines.append(f"خطوات اتنفذت: {rep.steps}")
    if rep.jobs:
        lines.append(f"مهام مجدولة اشتغلت: {rep.jobs}")
    if rep.files_sorted:
        lines.append(f"ملفات اترتبت: {rep.files_sorted}")
    if rep.first_at:
        lines.append(f"أول نشاط {rep.first_at}، آخر نشاط {rep.last_at}")
    if rep.refused:
        lines.append("")
        lines.append("خطوات اتوقفت للأمان:")
        lines.extend(f"  - {x}" for x in rep.refusals[:10])
    if rep.failures:
        lines.append("")
        lines.append("مهام مكتملتش:")
        lines.extend(f"  - {x}" for x in rep.failures[:10])
    return "\n".join(lines)
