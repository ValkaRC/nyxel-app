"""Perceive: one tree in, one decision-ready screen out, with its cost measured.

The "<100 ms perceive and decide" target has two halves. Perceive is ours: read
the tree, parse it into elements, prune it to indexed lines, fingerprint it.
Decide belongs to the model and is measured separately in `out/bench/loop.json`.

What this module can measure is desktop CPU on a simulated tree. What it cannot
measure is the phone's own read: the survey's 8-13 ms through a resident
AccessibilityService, against 2047 ms for `uiautomator dump` and 230 ms for a
screenshot, needs the device. There is no phone attached to this machine, so
every number printed here is labelled `desktop` and none of them is a phone
number. Saying that plainly is the point: a desktop millisecond quoted as a
phone millisecond is the kind of number that gets believed.
"""
from __future__ import annotations

import json
import os
import time

from .prune import prune, render_lines, token_estimate
from .uia import parse_uiautomator_xml

LABEL = "desktop CPU, simulated tree (no phone attached)"


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    pos = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[pos]


def _ms(fn, repeats: int) -> dict:
    fn()                                        # warm up imports, caches, allocator
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return {"p50_ms": round(_pct(samples, 0.50), 3),
            "p95_ms": round(_pct(samples, 0.95), 3),
            "max_ms": round(max(samples), 3),
            "runs": len(samples)}


def stage_timings(xml_text: str, repeats: int = 30, max_lines: int = 40) -> dict:
    """Parse, prune and fingerprint one tree, timed separately."""
    screen = parse_uiautomator_xml(xml_text)
    lines = prune(screen, max_lines=max_lines)
    parse_t = _ms(lambda: parse_uiautomator_xml(xml_text), repeats)
    prune_t = _ms(lambda: prune(screen, max_lines=max_lines), repeats)
    fp_t = _ms(lambda: screen.fingerprint(), repeats)
    text = render_lines(lines)
    # the other listing the planner may choose instead of the pruned one
    prompt = screen.to_prompt()
    return {
        "raw_nodes": xml_text.count("<node"),
        "nodes_in": len(screen.elements),
        "prompt_lines": len(prompt.splitlines()),
        "prompt_chars": len(prompt),
        "prompt_tokens": max(1, round(len(prompt) / 3)),
        "pruned_chars": len(text),
        "shorter": "pruned" if len(text) < len(prompt) else "prompt",
        "lines_out": len(lines),
        "tokens": token_estimate(lines),
        "chars": len(text),
        "parse": parse_t,
        "prune": prune_t,
        "fingerprint": fp_t,
        # what one perceive costs on this machine, before any model runs
        "perceive_p50_ms": round(parse_t["p50_ms"] + prune_t["p50_ms"] + fp_t["p50_ms"], 3),
        "perceive_p95_ms": round(parse_t["p95_ms"] + prune_t["p95_ms"] + fp_t["p95_ms"], 3),
    }


def heavy_tree(rows: int = 30) -> str:
    """A phone-shaped dump with the wrappers a real app really ships.

    Every list row is a clickable container wrapping a text child, the way
    WhatsApp and the settings app build them, plus zero-area decorations and a
    bottom action bar. This is the tree pruning exists for.
    """
    nodes = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<hierarchy rotation="0">',
             '<node class="android.widget.FrameLayout" package="com.example.app" '
             'bounds="[0,0][1080,2400]" clickable="false">']
    idx = 1
    for r in range(rows):
        top = 120 + r * 70
        nodes.append(
            f'<node index="{idx}" class="android.widget.LinearLayout" package="com.example.app" '
            f'bounds="[0,{top}][1080,{top + 70}]" clickable="true" enabled="true">')
        nodes.append(
            f'<node index="{idx + 1}" class="android.widget.TextView" package="com.example.app" '
            f'text="رسالة رقم {r}" bounds="[24,{top + 8}][900,{top + 62}]" clickable="false"/>')
        nodes.append(
            f'<node index="{idx + 2}" class="android.widget.ImageView" package="com.example.app" '
            f'bounds="[0,0][0,0]" clickable="false"/>')
        nodes.append('</node>')
        idx += 3
    nodes.append(
        f'<node index="{idx}" class="android.widget.EditText" package="com.example.app" '
        f'text="" bounds="[24,2180][900,2280]" clickable="true" focusable="true" '
        f'resource-id="com.example.app:id/entry"/>')
    nodes.append(
        f'<node index="{idx + 1}" class="android.widget.ImageButton" package="com.example.app" '
        f'content-desc="إرسال" bounds="[920,2180][1060,2280]" clickable="true" '
        f'resource-id="com.example.app:id/send"/>')
    nodes.append('</node></hierarchy>')
    return "\n".join(nodes)


def sim_trees() -> dict[str, str]:
    """Two screens from the simulated phone: the home screen and a chat list."""
    from .device import SimDevice

    dev = SimDevice(out_dir=".")
    out = {"home": dev.dump()}
    try:
        sc = parse_uiautomator_xml(out["home"])
        target = next((e for e in sc.elements if e.label == "واتساب"), None)
        if target is not None:
            dev.tap(*target.bounds.center)
            out["chatlist"] = dev.dump()
    except Exception:                           # a case that cannot be built is not a case
        pass
    return out


def report(cases: dict[str, str] | None = None, repeats: int = 30) -> dict:
    cases = cases if cases is not None else {
        **sim_trees(),
        "heavy-phone-tree": heavy_tree(30),
        # where pruning earns its keep: past the 40-line cap the alternative
        # listing keeps growing and the pruned one does not.
        "long-chat-list": heavy_tree(60),
    }
    out = {"label": LABEL, "note": (
        "Parse, prune and fingerprint only. The model's decision time is in "
        "out/bench/loop.json and is 87-94% of the wait. The phone's resident "
        "tree read (8-13 ms) is from the survey and is not measurable here."),
        "cases": {}}
    for name, xml in cases.items():
        out["cases"][name] = stage_timings(xml, repeats=repeats)
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="measure perceive on this machine")
    ap.add_argument("--repeats", type=int, default=30)
    ap.add_argument("--out", default=os.path.join("out", "bench", "perceive.json"))
    a = ap.parse_args(argv)
    res = report(repeats=a.repeats)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print(f"perceive: {res['label']}")
    print(f"{'case':22} {'raw':>4} {'nodes':>5} {'lines':>5} {'tok':>5} {'prompt':>6} "
          f"{'pick':>6} {'p50ms':>7} {'p95ms':>7}")
    for name, c in res["cases"].items():
        print(f"{name:22} {c['raw_nodes']:4} {c['nodes_in']:5} {c['lines_out']:5} {c['tokens']:5} "
              f"{c['prompt_tokens']:6} {c['shorter']:>6} {c['perceive_p50_ms']:7.2f} "
              f"{c['perceive_p95_ms']:7.2f}")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
