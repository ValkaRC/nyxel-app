"""Background jobs: recipes run by Windows Task Scheduler, one at a time.

Three rules, learned the hard way on Windows:
- Windows owns the waking. A task registered with schtasks survives a closed
  window and a reboot; a process we keep alive does not.
- One copy, ever. A lock file names the pid that holds it, and a lock whose pid
  is gone (or whose timestamp is absurdly old) is broken and logged, never waited on.
- The safety gate still applies. A scheduled step that sends, deletes, pays or
  changes a permission is refused when nobody is there to confirm it. Silence is
  not consent at 9am.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .recipes import Recipe, replay
from .safety import MODE_CONFIRM, MODE_DRYRUN, MODE_TRUSTED, SafetyPolicy

TASK_PREFIX = "aphone-"
STALE_AFTER_HOURS = 6


# --------------------------------------------------------------------- schedule
def parse_schedule(sched: dict) -> dict:
    """Validate and normalise a schedule: daily, interval or once."""
    kind = (sched or {}).get("kind", "")
    if kind == "daily":
        hh, mm = str(sched.get("at", "")).split(":")
        return {"kind": "daily", "at": f"{int(hh):02d}:{int(mm):02d}"}
    if kind == "interval":
        minutes = int(sched.get("minutes", 0))
        if minutes < 5:
            raise ValueError("interval must be at least 5 minutes")
        return {"kind": "interval", "minutes": minutes}
    if kind == "once":
        datetime.fromisoformat(sched["at"])  # raises if malformed
        return {"kind": "once", "at": sched["at"]}
    raise ValueError(f"unknown schedule kind: {kind!r}")


def next_fire(sched: dict, now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    s = parse_schedule(sched)
    if s["kind"] == "daily":
        hh, mm = (int(x) for x in s["at"].split(":"))
        nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        return nxt if nxt > now else nxt + timedelta(days=1)
    if s["kind"] == "interval":
        return now + timedelta(minutes=s["minutes"])
    return datetime.fromisoformat(s["at"])


# ------------------------------------------------------------------------- jobs
@dataclass
class Job:
    job_id: str
    name: str
    recipe: str
    schedule: dict
    mode: str = MODE_CONFIRM
    device: str = "windows"
    enabled: bool = True
    last_run: float = 0.0
    last_result: str = ""

    def to_dict(self) -> dict:
        return {"job_id": self.job_id, "name": self.name, "recipe": self.recipe,
                "schedule": self.schedule, "mode": self.mode, "device": self.device,
                "enabled": self.enabled, "last_run": self.last_run, "last_result": self.last_result}

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        return cls(**{k: d[k] for k in ("job_id", "name", "recipe", "schedule")},
                   **{k: d.get(k, v) for k, v in
                      (("mode", MODE_CONFIRM), ("device", "windows"), ("enabled", True),
                       ("last_run", 0.0), ("last_result", ""))})


class JobStore:
    def __init__(self, folder: str):
        self.folder = folder

    def path(self, job_id: str) -> str:
        return os.path.join(self.folder, f"{job_id}.json")

    def save(self, job: Job) -> str:
        os.makedirs(self.folder, exist_ok=True)
        with open(self.path(job.job_id), "w", encoding="utf-8") as fh:
            json.dump(job.to_dict(), fh, ensure_ascii=False, indent=2)
        return self.path(job.job_id)

    def load(self, job_id: str) -> Job:
        with open(self.path(job_id), encoding="utf-8") as fh:
            return Job.from_dict(json.load(fh))

    def list(self) -> list[Job]:
        if not os.path.isdir(self.folder):
            return []
        out = []
        for name in sorted(os.listdir(self.folder)):
            if name.endswith(".json"):
                try:
                    out.append(self.load(name[:-5]))
                except (OSError, ValueError, KeyError):
                    continue
        return out


# --------------------------------------------------------------- windows tasks
def schtasks_create(exe: str, job: Job) -> list[str]:
    """The exact schtasks command for one job. User level: no admin needed."""
    s = parse_schedule(job.schedule)
    task_name = TASK_PREFIX + job.job_id
    action = f'"{exe}" job run {job.job_id}'
    cmd = ["schtasks", "/Create", "/TN", task_name, "/TR", action, "/F"]
    if s["kind"] == "daily":
        cmd += ["/SC", "DAILY", "/ST", s["at"]]
    elif s["kind"] == "interval":
        cmd += ["/SC", "MINUTE", "/MO", str(s["minutes"])]
    else:
        dt = datetime.fromisoformat(s["at"])
        cmd += ["/SC", "ONCE", "/SD", dt.strftime("%m/%d/%Y"), "/ST", dt.strftime("%H:%M")]
    return cmd


def schtasks_delete(job_id: str) -> list[str]:
    return ["schtasks", "/Delete", "/TN", TASK_PREFIX + job_id, "/F"]


def schtasks_query(job_id: str) -> list[str]:
    return ["schtasks", "/Query", "/TN", TASK_PREFIX + job_id]


def install_task(exe: str, job: Job, dry_run: bool = True, runner=None,
                 timeout: float = 60.0) -> dict:
    cmd = schtasks_create(exe, job)
    if dry_run or os.name != "nt":
        return {"installed": False, "command": cmd,
                "note": "not run" if os.name != "nt" else "dry run"}
    return run_schtasks(cmd, runner=runner, timeout=timeout)


def run_schtasks(cmd: list[str], runner=None, timeout: float = 60.0) -> dict:
    """Run schtasks with a clock on it.

    schtasks has been known to sit on a prompt (an existing task, a permission
    question). A scheduler install that never returns must say so, not hang. Split
    out from `install_task` so this path is testable on a machine that is not
    Windows, where the real call is never made.
    """
    run = runner or subprocess.run
    try:
        proc = run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"installed": False, "command": cmd, "output": "",
                "note": f"schtasks timed out after {timeout:.0f}s"}
    return {"installed": proc.returncode == 0, "command": cmd,
            "output": (proc.stdout or proc.stderr)[-400:]}


# --------------------------------------------------------------------- locking
class JobLock:
    """One runner per job. A dead runner's lock is broken, not waited on."""

    def __init__(self, path: str):
        self.path = path
        self.held = False
        self.broke_stale = False

    def _pid_alive(self, pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def _stale(self) -> bool:
        try:
            with open(self.path, encoding="utf-8") as fh:
                info = json.load(fh)
        except (OSError, ValueError):
            return True
        age = time.time() - float(info.get("ts", 0))
        pid = int(info.get("pid", 0))
        if age > STALE_AFTER_HOURS * 3600:
            return True
        return not self._pid_alive(pid)

    def acquire(self) -> bool:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"pid": os.getpid(), "ts": time.time()}, fh)
                self.held = True
                return True
            except FileExistsError:
                if self._stale():
                    self.broke_stale = True
                    try:
                        os.remove(self.path)
                    except OSError:
                        return False
                    continue
                return False
        return False

    def release(self) -> None:
        if self.held:
            try:
                os.remove(self.path)
            except OSError:
                pass
            self.held = False


# ------------------------------------------------------------------------ run
@dataclass
class JobRun:
    ok: bool
    ran: int = 0
    reason: str = ""
    refused: list[str] = field(default_factory=list)
    log: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "ran": self.ran, "reason": self.reason,
                "refused": self.refused, "log": self.log}


def run_job(job: Job, device, store: JobStore, lock_dir: str | None = None,
            now: float | None = None) -> JobRun:
    """Run one job now, under a lock, with the safety gate on."""
    lock_dir = lock_dir or os.path.join(store.folder, ".locks")
    lock = JobLock(os.path.join(lock_dir, f"{job.job_id}.lock"))
    if not lock.acquire():
        return JobRun(ok=False, reason="another run of this job is already going")
    try:
        recipe = Recipe.load(job.recipe)
        log_path = os.path.join(lock_dir, f"{job.job_id}.jsonl")
        policy = SafetyPolicy(mode=job.mode, confirmer=None, log_path=log_path)
        out = replay(recipe, device, dry_run=(job.mode == MODE_DRYRUN), guard=policy)
        run = JobRun(ok=out.ok, ran=out.ran, reason=out.reason, log=out.log)
        if not out.ok and "safety stop" in (out.reason or ""):
            run.refused.append(out.reason)
        job.last_run = now or time.time()
        job.last_result = "ok" if out.ok else (out.reason or "failed")
        store.save(job)
        return run
    finally:
        lock.release()
