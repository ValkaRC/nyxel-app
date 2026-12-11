"""Line coverage per module, without a third-party dependency."""
from __future__ import annotations

import dis
import os
import sys


def _executable_lines(path: str) -> set[int]:
    try:
        with open(path, encoding="utf-8") as fh:
            code = compile(fh.read(), path, "exec")
    except (OSError, SyntaxError):
        return set()
    lines: set[int] = set()
    stack = [code]
    while stack:
        co = stack.pop()
        for _, _, lineno in co.co_lines():
            if lineno:
                lines.add(lineno)
        stack.extend(c for c in co.co_consts if hasattr(c, "co_lines"))
    return lines


def measure(fn) -> dict:
    """Run fn() and report which aphone lines executed."""
    hit: dict[str, set[int]] = {}

    def tracer(frame, event, arg):
        if event == "line":
            name = frame.f_code.co_filename
            if os.sep + "aphone" + os.sep in name:
                hit.setdefault(name, set()).add(frame.f_lineno)
        return tracer

    # restore whatever tracer was there before, not None: a test inside the measured run may
    # measure something itself, and turning tracing off on the way out silently stopped the
    # outer measurement for every test after it - which is why two modules that have tests
    # came back at 7% and 24% in the full lab while the same tests measured them at 65% and 85%
    previous = sys.gettrace()
    sys.settrace(tracer)
    try:
        fn()
    finally:
        sys.settrace(previous)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = {}
    for path, lines in hit.items():
        total = _executable_lines(path)
        if not total:
            continue
        covered = len(lines & total)
        # forward slashes everywhere: the exemption table is written with them, and on
        # Windows relpath hands back backslashes, which quietly exempted nothing - three
        # exempt modules were reported as coverage failures on the runner for that reason
        out[os.path.relpath(path, os.path.dirname(root)).replace(os.sep, "/")] = {
            "covered": covered, "total": len(total),
            "pct": round(100.0 * covered / len(total), 1),
        }
    return dict(sorted(out.items(), key=lambda kv: kv[1]["pct"]))
