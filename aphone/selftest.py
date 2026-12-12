"""Selftest: one run that produces one zip to send back.

The point is to make the one surface I cannot test here - real Windows UI
Automation - testable by the person who has the machine. It runs the real
driver against a scratch Notepad, screenshots what it saw, and writes a log.
"""
from __future__ import annotations

import json
import os
import platform
import socket
import subprocess
import sys
import time
from .console import ascii_only, say
import zipfile
from datetime import datetime

from .paths import app_root

ROOT = app_root()


def _safe(fn, label: str, report: dict, results: dict) -> object:
    try:
        out = fn()
        results[label] = {"ok": True, "detail": out if isinstance(out, (str, int, float, bool)) else "ok"}
        return out
    except Exception as exc:
        results[label] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return None


def _windows_check(out_dir: str, results: dict) -> None:
    """Drive a scratch Notepad through the real pywinauto driver."""
    from aphone.backends.windows import WindowsDevice, PywinautoDriver

    proc = subprocess.Popen(["notepad.exe"])
    time.sleep(2.0)
    try:
        driver = _safe(lambda: PywinautoDriver(), "uia.driver_starts", {}, results)
        if driver is None:
            return
        dev = WindowsDevice(driver)
        screen = _safe(lambda: dev.screen(), "uia.reads_tree", {}, results)
        if screen is None:
            return
        results["uia.element_count"] = {"ok": True, "detail": len(screen.elements)}
        results["uia.labels"] = {"ok": True,
                                 "detail": [e.label for e in screen.elements if e.label][:20]}
        dev.screenshot(os.path.join(out_dir, "01_tree_read.png"))

        edit = [e for e in screen.elements if e.editable]
        if not edit:
            results["uia.found_text_field"] = {"ok": False, "error": "no editable control in Notepad"}
            return
        results["uia.found_text_field"] = {"ok": True, "detail": edit[0].idx}
        x, y = edit[0].bounds.center
        _safe(lambda: dev.tap(x, y), "uia.click", {}, results)
        time.sleep(0.5)
        _safe(lambda: dev.type_text("مرحبا من الوكيل العربي"), "uia.types_arabic", {}, results)
        time.sleep(0.8)
        dev.screenshot(os.path.join(out_dir, "02_after_typing.png"))
        after = _safe(lambda: dev.screen(), "uia.reads_tree_after_typing", {}, results)
        typing = dict(getattr(dev, "last_typing", {}) or {})
        results["uia.typing_path"] = {"ok": bool(typing.get("path")), "detail": typing,
                                      "note": "keys, then the control's value, then paste; "
                                              "each one is read back before it counts"}
        if after is not None:
            text = " ".join(e.text for e in after.elements)
            landed = "مرحبا" in text
            blind = bool(typing.get("blind"))
            results["uia.arabic_landed"] = {
                "ok": landed, "detail": text[:160], "typing": typing, "blind": blind,
                "note": "" if landed else
                ("could not see the field: the readback returned the control's name, so "
                 "this is not evidence that the text failed to arrive"
                 if blind else
                 "the text never reached the control; typing says which mechanisms were "
                 "tried and what the field held after each")}
        # the case that has to be impossible to hide: a blinded readback must report
        # "cannot see", never "did not land". A verifier that confuses the two reports
        # false failures and, with the same confidence, false successes.
        try:
            from aphone.backends.windows import type_into as _type_into

            class _Blind:
                def type_text(self, t):
                    pass

                def type_value(self, t):
                    pass

                def type_paste(self, t):
                    pass

            blinded = _type_into(_Blind(), "مرحبا",
                                 lambda: {"text": "Text Editor", "reader": "", "blind": True})
            results["uia.blind_readback"] = {
                "ok": blinded.get("landed") is None and bool(blinded.get("blind")),
                "detail": blinded,
                "note": "a blinded readback must say cannot-see, not did-not-land"}
        except Exception as exc:
            results["uia.blind_readback"] = {"ok": False,
                                             "error": f"{type(exc).__name__}: {exc}"}
    finally:
        try:
            proc.terminate()
        except Exception:
            pass


def _model_check(results: dict) -> None:
    """Prove the model file and llama binary actually work together."""
    from aphone.hardware import probe, llama_binary, model_dir, resolve_model
    from aphone.planner import LocalPlanner, PlannerConfig
    from aphone.schema import Screen

    mdir = model_dir(ROOT)
    info = probe(mdir)
    model, _tier = resolve_model(ROOT)
    binary = llama_binary(ROOT)
    results["model.file_present"] = {"ok": os.path.exists(model), "detail": info["model_file"]}
    results["model.llama_present"] = {"ok": os.path.exists(binary), "detail": binary}
    if not (os.path.exists(model) and os.path.exists(binary)):
        return
    planner = LocalPlanner(PlannerConfig(model_path=model, llama_bin=binary,
                                         threads=info["threads"], ctx=1024))
    screen = Screen(elements=[], width=1080, height=2400)
    t0 = time.time()
    action = _safe(lambda: planner.plan("اضغط على الزر", screen, [], "", "", "", ""),
                   "model.answers", {}, results)
    if action is not None:
        results["model.latency_s"] = {"ok": True, "detail": round(time.time() - t0, 1)}
        results["model.action"] = {"ok": True, "detail": action.to_dict()}


def _translate_check(results: dict, planner=None) -> None:
    """The cross-language reading: the search (gated) and the model (recorded).

    The logic lives in `aphone.history.crosslang`, where it can be tested without a
    model, a window or a zip. This is the wiring and the planner.
    """
    from aphone.history.crosslang import reading

    ask = None
    if planner is None:
        from aphone.hardware import llama_binary, model_dir, probe, resolve_model
        from aphone.planner import LocalPlanner, PlannerConfig
        info = probe(model_dir(ROOT))
        model, _tier = resolve_model(ROOT)
        binary = llama_binary(ROOT)
        if os.path.exists(model) and os.path.exists(binary):
            planner = LocalPlanner(PlannerConfig(model_path=model, llama_bin=binary,
                                                 threads=info["threads"], ctx=1024))
    if planner is not None:
        ask = lambda prompt: planner._run(prompt, 'root ::= "{" .* "}"', "translate.gbnf")
    out = reading(ask=ask)
    results["history.cross_language"] = out["search"]
    results["model.translates"] = out["model"]


def _voice_check(results: dict) -> None:
    """Speaks one short Arabic sentence and reports what the machine can do."""
    from .voice import voice_status
    st = voice_status(os.path.join(ROOT, "models"))
    if st["tts_available"]:
        results["voice"] = {"ok": True, "detail": st}
        return
    # no Arabic voice: not a failure of the program, a missing Windows voice
    results["voice"] = {"ok": None, "detail": st,
                        "note": "no Arabic TTS voice on this machine; text mode still works"}


def _sim_check(out_dir: str, results: dict) -> None:
    """Prove the whole pipeline works with no phone and no desktop."""
    from aphone.agent import Agent
    from aphone.device import SimDevice
    from aphone.hardware import probe, llama_binary, model_dir, resolve_model
    from aphone.planner import LocalPlanner, PlannerConfig

    mdir = model_dir(ROOT)
    info = probe(mdir)
    model, _tier = resolve_model(ROOT)
    binary = llama_binary(ROOT)
    if not (os.path.exists(model) and os.path.exists(binary)):
        results["pipeline"] = {"ok": False, "error": "model or llama missing"}
        return
    planner = LocalPlanner(PlannerConfig(model_path=model, llama_bin=binary,
                                         threads=info["threads"], ctx=2048))
    device = SimDevice(out_dir=out_dir)
    agent = Agent(planner, device, "افتح واتساب", out_dir, max_steps=5, verbose=False)
    res = agent.run()
    opened = device.phone.screen == "chatlist"
    results["pipeline"] = {"ok": opened, "detail": f"steps={len(res.steps)} screen={device.phone.screen}",
                           "seconds": round(res.seconds, 1)}


def run_selftest(out_zip: str = "") -> int:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    work = os.path.join(ROOT, "logs", f"selftest-{stamp}")
    os.makedirs(work, exist_ok=True)
    results: dict = {}

    from aphone.hardware import probe, model_dir
    info = probe(model_dir(ROOT))
    results["environment"] = {"ok": True, "detail": {
        "os": platform.system(), "release": platform.release(), "version": platform.version(),
        "machine": platform.machine(), "python": platform.python_version(),
        "hostname": socket.gethostname(), "frozen": bool(getattr(sys, "frozen", False)),
    }}
    results["hardware"] = {"ok": True, "detail": info}

    say("1/5 machine and model ...")
    _model_check(results)
    _translate_check(results)

    say("2/5 Arabic voice ...")
    _voice_check(results)

    say("3/5 the whole path on a simulated screen ...")
    _sim_check(os.path.join(work, "sim"), results)

    if platform.system() == "Windows":
        say("4/5 reading Windows windows ...")
        _windows_check(work, results)
    else:
        results["uia"] = {"ok": None, "detail": "not Windows, skipped"}

    say("5/5 writing the file ...")
    with open(os.path.join(work, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=2)

    checks = [v for k, v in results.items() if isinstance(v, dict) and "ok" in v]
    failed = [k for k, v in results.items() if isinstance(v, dict) and v.get("ok") is False]
    summary = {
        "passed": sum(1 for v in checks if v.get("ok") is True),
        "failed": failed,
        "skipped": sum(1 for v in checks if v.get("ok") is None),
    }
    with open(os.path.join(work, "summary.txt"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(summary, ensure_ascii=False, indent=2))

    if not out_zip:
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        base = desktop if os.path.isdir(desktop) else os.path.expanduser("~")
        out_zip = os.path.join(base, f"aphone-selftest-{stamp}.zip")
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, _dirs, files in os.walk(work):
            for f in files:
                full = os.path.join(dirpath, f)
                zf.write(full, os.path.relpath(full, work))

    typing = (results.get("uia.typing_path") or {}).get("detail") or {}
    if typing:
        # one line, in the log, that says how the text got in and what the field held
        say(f"typing: {typing.get('path') or 'nothing'} | "
            f"tried: {', '.join(typing.get('tried') or []) or '-'} | "
            f"the field held: {ascii_only((typing.get('seen') or '')[:40])}")
    tr = (results.get("model.translates") or {}).get("detail") or {}
    if tr:
        # one line in the log: what the model did with the words, both ways
        say(f"translation: {', '.join(tr.get('en_terms') or []) or '-'} -> "
            f"{', '.join(tr.get('en_alt') or []) or 'nothing'} | "
            f"{ascii_only(', '.join(tr.get('ar_terms') or [])) or '-'} -> "
            f"{ascii_only(', '.join(tr.get('ar_alt') or [])) or 'nothing'} "
            f"({tr.get('seconds', 0)} s)")
    say(f"\ncheck finished. passed {summary['passed']}, failed {len(failed)}.")
    if failed:
        say("failed: " + ", ".join(failed))
    say(f"send this file back: {out_zip}")
    return 0 if not failed else 1
