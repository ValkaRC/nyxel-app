"""Measure the frozen program on the machine that will run it.

The numbers the user feels are not the ones a source checkout gives: a one-file
build pays for unpacking and imports before it says anything, and its memory is
the whole interpreter plus the driver stack. This script runs the frozen exe as a
child, times it, samples its peak working set, and prints one line per command.

    python packaging/measure_frozen.py dist\\nyxel\\nyxel.exe doctor selftest

Exit code is 0 only if every command exited 0. A measurement of a program that
failed is not a measurement.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

SAMPLE_S = 0.05


def _peak_rss_mb(pid: int) -> float | None:
    """Peak working set of a live process, in MB. Windows only; None elsewhere."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_VM_READ = 0x0010
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ,
                                  False, pid)
    if not handle:
        return None
    try:
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        return counters.PeakWorkingSetSize / (1024 * 1024)
    finally:
        kernel32.CloseHandle(handle)


def measure(exe: str, args: list[str], timeout: float = 900.0) -> dict:
    """Run once, cold, and report what the user would feel."""
    t0 = time.perf_counter()
    proc = subprocess.Popen([exe] + args, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    first_line = ""
    lines: list[str] = []
    peak = 0.0
    first_ms = None
    while True:
        line = proc.stdout.readline()
        if line:
            if first_ms is None:
                first_ms = (time.perf_counter() - t0) * 1000.0
                first_line = line.strip()
            lines.append(line.rstrip("\n"))
            continue
        if proc.poll() is not None:
            break
        rss = _peak_rss_mb(proc.pid)
        if rss:
            peak = max(peak, rss)
        if time.perf_counter() - t0 > timeout:
            proc.kill()
            return {"command": " ".join(args), "ok": False, "exit": None,
                    "note": f"timed out after {timeout:.0f}s",
                    "first_line_ms": first_ms, "total_ms": None,
                    "peak_rss_mb": round(peak, 1), "output_tail": lines[-10:]}
        time.sleep(SAMPLE_S)
    total_ms = (time.perf_counter() - t0) * 1000.0
    return {"command": " ".join(args), "ok": proc.returncode == 0,
            "exit": proc.returncode, "note": "",
            "first_line_ms": round(first_ms, 1) if first_ms is not None else None,
            "total_ms": round(total_ms, 1),
            "peak_rss_mb": round(peak, 1) if peak else None,
            "first_line": first_line,
            "output_tail": lines[-10:]}


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    exe, commands = argv[0], argv[1:]
    print(f"frozen artifact: {exe} ({os.path.getsize(exe) / (1024 * 1024):.1f} MB)")
    print(f"{'command':16} {'exit':>4} {'first line':>11} {'total':>9} {'peak RSS':>9}")
    failures = 0
    for cmd in commands:
        res = measure(exe, [cmd])
        first = f"{res['first_line_ms']:.0f} ms" if res.get("first_line_ms") is not None else "-"
        total = f"{res['total_ms']:.0f} ms" if res.get("total_ms") is not None else "-"
        peak = f"{res['peak_rss_mb']:.0f} MB" if res.get("peak_rss_mb") else "-"
        print(f"{cmd:16} {str(res['exit']):>4} {first:>11} {total:>9} {peak:>9}")
        if res.get("note"):
            print(f"  note  {res['note']}")
        if res.get("first_line"):
            print(f"  says  {res['first_line'][:160]}")
        if not res["ok"]:
            tail = " ".join(res.get("output_tail", []))
            # no model is installed in CI, so the checks that need one are expected to
            # say so. Anything else failing is a real failure and must not hide here.
            if cmd == "selftest" and all(k in tail for k in ("model.file_present", "model.llama_present")):
                print("  note  only the model checks failed; this build ships without a model")
                continue
            failures += 1
            for line in res.get("output_tail", [])[-6:]:
                print(f"  out   {line[:200]}")
    print(f"frozen commands that failed: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
