"""One entry point for everything the user does.

    aphone doctor                 what this machine is and which model it picked
    aphone run "..."              do a task
    aphone selftest               check the machine and write a zip to send back
    aphone install                download the model and llama.cpp (first run)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime

from .hardware import probe, llama_binary, model_dir, resolve_model
from .safety import MODE_CONFIRM, MODE_DRYRUN, MODE_TRUSTED, SafetyPolicy

from . import paths
from .console import say
from .paths import app_root

ROOT = app_root()
MODEL_DIR = model_dir(ROOT)
LOG_DIR = paths.log_dir(ROOT)


# A dialog nobody answers must not stop the program. An unattended run (a
# scheduled job, a locked screen, a runner with a window station and no human)
# used to sit in a modal message box forever: the step never ran, nothing was
# reported, and the process never ended. Silence is not a yes, and it is not a
# wait either.
CONFIRM_TIMEOUT_S = float(os.environ.get("APHONE_CONFIRM_TIMEOUT_S", "120"))


def _gui_confirm(question: str, timeout_s: float | None = None) -> tuple[bool, bool]:
    """(answered, value). Unanswered means the timer closed it, which is a no.

    The timer is scheduled on the Tk root before the modal box opens; Tk keeps
    servicing `after` callbacks inside the modal loop, so destroying the root is
    what ends the wait.
    """
    timeout_s = CONFIRM_TIMEOUT_S if timeout_s is None else timeout_s
    try:
        import tkinter as tk
        from tkinter import messagebox
    except Exception:
        return False, False
    root = None
    answer = {"answered": False, "value": False}
    try:
        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        root.after(max(1, int(timeout_s * 1000)), root.destroy)
        answer["value"] = bool(messagebox.askyesno("تأكيد", question, parent=root))
        answer["answered"] = True
    except (Exception, KeyboardInterrupt):
        # a headless machine raises here, a destroyed root raises too, and the Windows
        # runner delivers a stray ctrl+c that arrives as a KeyboardInterrupt inside
        # tkinter.Tk(). None of the three is a reason to kill an unattended run.
        return answer["answered"], answer["value"]
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
    return answer["answered"], answer["value"]


def _confirm_dialog(category: str, label: str, word: str, allow_gui: bool = True,
                    timeout_s: float | None = None) -> bool:
    """Ask the human. GUI when there is a desktop, console otherwise."""
    question = (f"الوكيل عايز يعمل حاجة خطيرة:\n\n{label}\n\nالنوع: {category}\n\n"
                f"توافق؟")
    if allow_gui:
        answered, value = _gui_confirm(question, timeout_s=timeout_s)
        if answered:
            return value
    # the console cannot render Arabic, so it says the same thing in English and the
    # Arabic stays where it renders: the dialog above, and the readme
    say("")
    say("the agent wants to do something it cannot undo.")
    say(f"kind: {category}")
    try:
        if not sys.stdin or not sys.stdin.isatty():
            raise EOFError("no console")
        return input("type yes to approve: ").strip().lower() in ("yes", "y", "نعم", "ايوه")
    except (EOFError, OSError):
        # No console to ask on: a scheduled job, a service, a pipe. Silence is
        # not a yes, and it is not a crash either - the step is simply not run.
        say("no console to ask on, so this step will not run. "
            "Run it yourself, or pass --yes.")
        return False


def _planner(_dir: str, threads: int, server: bool = False):
    from .planner import LocalPlanner, PlannerConfig
    info = probe(model_dir(ROOT))
    model_path, tier = resolve_model(ROOT)
    info["tier"], info["tier_label"], info["model_file"] = tier.key, tier.label, os.path.basename(model_path)
    if not os.path.exists(model_path):
        raise SystemExit(f"model missing: {model_path}\nrun: aphone install")
    return LocalPlanner(PlannerConfig(model_path=model_path, llama_bin=llama_binary(ROOT),
                                      threads=threads, ctx=2048, server=server)), info


def helper_status(reader=None, timeout: float = 0.4) -> dict:
    """Is a resident helper answering on the phone port, right now?

    Doctor has to answer this without a phone and without waiting: a machine with
    no helper is the normal case, and a doctor that hangs for it is useless.
    """
    from .treeio import ResidentReader
    r = reader or ResidentReader(timeout=timeout)
    answers = r.available()
    return {"answers": answers, "address": f"{r.host}:{r.port}",
            "note": "" if answers else (getattr(r, "last_error", "") or "no helper answering")}


def cmd_mic_check(_args) -> int:
    """Can this build actually capture? The answer is an exit code, not an adjective.

    The runner has no microphone, so this can prove the module and the PortAudio library
    load and that the device list is readable, and report the device count. When a device
    is present it also opens a short stream and prints the peak it measured. A build whose
    frozen exe cannot import sounddevice, or cannot load PortAudio, exits 1 here and the
    job that produced it goes red - which is the only way a deaf build stops shipping.
    """
    out = {"sounddevice": "", "portaudio": "", "import_error": "", "devices": [],
           "opened": False, "peak_dbfs": None, "error": ""}
    try:
        import sounddevice as sd
        out["sounddevice"] = str(getattr(sd, "__version__", "?"))
        out["portaudio"] = str(getattr(sd, "_libname", "") or "")
    except Exception as exc:                             # noqa: BLE001
        out["import_error"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(out, ensure_ascii=True, indent=2))
        print("mic-check: FAIL the build cannot import sounddevice")
        return 1
    try:
        import numpy as np
        from . import live
        out["devices"] = [d["name"] for d in live.input_devices(sd)]
        rate = live.pick_rate(sd, None) if out["devices"] else None
        if rate:
            data = sd.rec(int(rate * 0.4), samplerate=rate, channels=1,
                          dtype="float32", device=None)
            sd.wait()
            audio = np.asarray(data, dtype=np.float32).reshape(-1)
            peak = float(np.abs(audio).max()) if audio.size else 0.0
            out["opened"] = True
            out["peak_dbfs"] = round(20.0 * float(np.log10(peak)), 1) if peak > 0 else -120.0
    except Exception as exc:                             # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    print(json.dumps(out, ensure_ascii=True, indent=2))
    if out["import_error"]:
        return 1
    # no device is not a failure here: the runner has no microphone. A device that cannot
    # be opened IS a failure, because that is the defect this command exists to catch.
    if out["devices"] and not out["opened"]:
        print("mic-check: FAIL a device is listed but no stream opened")
        return 1
    print("mic-check: OK sounddevice and PortAudio load in this build"
          + (f"; {len(out['devices'])} input device(s)" if out["devices"] else
             "; no input device on this machine"))
    return 0


def cmd_doctor(_args) -> int:
    # what the agent will actually load, which is not always what RAM would pick:
    # a config.json naming a model wins, and a doctor that reports the RAM pick then
    # says model_present false while the program runs the file it found. The size and
    # the URL are taken from the same tier as the file named, never from the RAM pick.
    from .hardware import doctor_info

    info = doctor_info(ROOT, probe_fn=probe, resolve_fn=resolve_model)
    info["phone_helper"] = helper_status()
    # ensure_ascii=True on purpose: the console cannot render the Arabic labels, and a
    # JSON line with \u escapes is still the same object to whoever reads it back
    print(json.dumps(info, ensure_ascii=True, indent=2))
    return 0


def _make_device(kind: str, out_dir: str):
    if kind == "windows":
        from .backends.windows import WindowsDevice, PywinautoDriver
        return WindowsDevice(PywinautoDriver())
    if kind == "android":
        from .device import AdbDevice
        dev = AdbDevice()
        dev.require_device()
        return dev
    if kind == "helper":
        # the resident helper on the phone: fast tree reads and actions on one socket
        from .helperdev import connect
        return connect(out_dir=out_dir)
    from .device import SimDevice
    return SimDevice(out_dir=out_dir)



def _planner_chain(inner, corrections_path: str, use_retrieval: bool = True):
    """The order the agent thinks in: a taught rule first, then a slice, then the model."""
    from .corrections import CorrectionStore, CorrectedPlanner
    from .retrieve import RetrievingPlanner
    base = RetrievingPlanner(inner) if use_retrieval else inner
    return CorrectedPlanner(base, CorrectionStore(corrections_path))


def _command_path(task: str, out_dir: str, policy=None, ask=None, seq: int = 0):
    """Try the direct way first. Returns None when the screen path should run."""
    from . import apps
    res = apps.resolve(task)
    if res.kind == "system":
        from . import systemops
        out = systemops.run(res.system, root=ROOT)
        return {"ok": bool(out.get("ok")), "how": "system",
                "reason": out.get("why", ""), "saved": out.get("saved", ""),
                "why": res.why}
    if res.kind == "none":
        return {"ok": False, "reason": res.why, "how": "command"}
    if res.kind == "choose":
        pick = None
        options = list(res.options)
        if options:
            say("more than one program has this name:")
            for i, o in enumerate(options, 1):
                say(f"  {i}. {o['program']}")
            try:
                answer = input("number: ").strip()
                if answer.isdigit() and 1 <= int(answer) <= len(options):
                    pick = options[int(answer) - 1]
            except (EOFError, OSError):
                pick = None
        if pick is None:
            return {"ok": False, "how": "command",
                    "reason": "فيه أكتر من برنامج بالاسم ده ومش هختار مكانك: "
                              + "، ".join(o["name"] for o in options)}
        from .apps import Command, Resolution
        res = Resolution(kind="command", why=res.why,
                         command=Command(program=pick["program"],
                                         args=list(pick.get("args") or []),
                                         intent="open", why=f"أفتح {pick['name']}"))
    if not res.by_command:
        return None
    cmd = res.command
    if cmd.writes == "{file}":
        notes = os.path.join(out_dir, "notes")
        os.makedirs(notes, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        suffix = f"-{seq + 1}" if seq else ""
        candidate = os.path.join(notes, f"note-{stamp}{suffix}.txt")
        n = 1
        while os.path.exists(candidate):          # never write over an earlier note
            n += 1
            candidate = os.path.join(notes, f"note-{stamp}{suffix}-{n}.txt")
        cmd.writes = candidate
        cmd.args = [cmd.writes if a == "{file}" else a for a in cmd.args]
    needs_yes = bool(cmd.writes)
    if needs_yes and ask is not None:
        if not ask("write", f"كتابة ملف: {cmd.writes}", "write"):
            return {"ok": False, "reason": "اتلغى: مفيش موافقة على كتابة الملف", "how": "command"}
    if cmd.writes:
        from . import apps as apps_mod
        ok, why = apps_mod.check(cmd, allow_write=True)
        if not ok:
            return {"ok": False, "reason": why, "how": "command"}
        text = task.split(":", 1)[1].strip() if ":" in task else ""
        with open(cmd.writes, "w", encoding="utf-8") as fh:
            fh.write(text)
        out = {"ok": True, "how": "command", "wrote": cmd.writes, "argv": [cmd.program] + cmd.args}
        if policy is not None:
            policy.log({"event": "command", "program": cmd.program, "args": cmd.args,
                        "wrote": cmd.writes, "why": cmd.why})
        return out
    out = apps.run(cmd)
    out["how"] = "command"
    if policy is not None:
        policy.log({"event": "command", "program": cmd.program, "args": cmd.args,
                    "ok": out.get("ok"), "why": cmd.why})
    return out


def cmd_run(args) -> int:
    from .agent import Agent
    from .goals import SendMessageGoal, ContainsTextGoal

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(LOG_DIR, stamp)
    os.makedirs(out, exist_ok=True)
    mode = MODE_DRYRUN if args.dry_run else (MODE_TRUSTED if args.yes else MODE_CONFIRM)
    # One destination, one writer. On Windows the bytes are encrypted with DPAPI;
    # elsewhere they are plain JSONL in the same file, so the report reads one log.
    from .securelog import SecureLog
    secure = SecureLog(paths.run_log(out), allow_plaintext=(os.name != "nt"))
    policy = SafetyPolicy(mode=mode, confirmer=_confirm_dialog, secure_log=secure)
    policy.log({"event": "run_start", "task": args.task, "message": args.message,
                "device": args.device, "mode": mode})

    from . import plan as plan_mod
    preview = plan_mod.make(args.task)
    compound = len(preview.steps) > 1
    if compound:
        # a sentence with more than one job is shown before anything runs
        say(f"plan: {len(preview.steps)} steps")
        for _s in preview.steps:
            say(f"  step {_s.number}: {_s.kind}")
        say("")
    targets = [s.text for s in preview.steps] if compound else [args.task]

    # command first: a step the machine can do directly never touches a screen
    ran = []
    for seq, text in enumerate(targets):
        direct = None
        if not getattr(args, "no_command", False):
            direct = _command_path(text, out, policy,
                                   ask=(_confirm_dialog if mode == MODE_CONFIRM else None),
                                   seq=seq)
        if direct is not None:
            # A command that was refused or failed is not a command that ran. The
            # old print said "done" either way, which is the worst thing a report
            # can do.
            if not direct.get("ok"):
                say("not done. The log next to the run says why.")
                say(f"log: {paths.run_log(out)}")
                return 1
            done = direct.get("wrote") or (direct.get("stdout") or "").strip()[:200]
            if done:
                say(f"done by a direct command: {done}")
            elif direct.get("detached"):
                say("opened the program on screen.")
            else:
                say("done by a direct command.")
            ran.append(direct)
            continue
        if compound:
            say(f"this step runs on the screen: {text}")
        break          # a screen step runs the agent below, with the whole sentence
    else:
        print(f"log: {paths.run_log(out)}")
        return 0 if all(r.get("ok") for r in ran) else 1

    raw, info = _planner(MODEL_DIR, args.threads or info_threads(),
                         server=getattr(args, "server", False))
    planner = _planner_chain(raw, _corrections_path(),
                             use_retrieval=not getattr(args, "no_retrieval", False))
    device = _make_device(args.device, out)
    from .goals import from_task as _goal_for
    goal = _goal_for(args.task, args.message, args.contact)
    if getattr(args, "search", False):
        from . import graph as graph_mod

        if goal is None:
            say("search needs one more thing checked at the end: use --message")
            return 2
        graph_path = paths.graph_path(ROOT)
        from .history import open_recorder
        recorder = open_recorder(ROOT, device=getattr(device, "kind", args.device),
                                 model=os.path.basename(getattr(raw.cfg, "model_path", "")),
                                 enabled=not getattr(args, "no_history", False))
        from . import certify as certify_mod
        res = graph_mod.run_search(device, args.task, goal, raw, graph_path=graph_path,
                                   max_steps=args.max_steps, message=args.message,
                                   recorder=recorder,
                                   version=certify_mod.current_version(
                                       os.path.basename(getattr(raw.cfg, "model_path", "")),
                                       graph_mod.Graph(graph_path)))
        recorder.close()
        if hasattr(raw, "close"):
            raw.close()
        say("\ndone" if res.ok else "\nnot completed. The log next to the run says why.")
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0 if res.ok else 1
    from .history import open_recorder
    recorder = open_recorder(ROOT, device=getattr(device, "kind", args.device),
                             model=os.path.basename(getattr(raw.cfg, "model_path", "")),
                             enabled=not getattr(args, "no_history", False))
    agent = Agent(planner, device, args.task, out, max_steps=args.max_steps,
                  message=args.message, goal=goal, guard=policy, contact=args.contact,
                  recorder=recorder)
    result = agent.run()
    recorder.close()
    if hasattr(raw, "close"):
        raw.close()
    agent.save(result)
    say("\ndone" if result.success else "\nnot completed. The log next to the run says why.")
    print(f"log: {paths.run_log(out)}")
    return 0 if result.success else 1


def info_threads() -> int:
    from .hardware import threads_for, cpu_cores
    return threads_for(cpu_cores())


def _history_model():
    """The model, asked one question: which slice of the past is this about.

    It never answers the question itself. If the model is missing or answers
    nonsense, the query falls back to the words in the sentence and says so.
    """
    try:
        raw, _info = _planner(MODEL_DIR, info_threads())
    except (SystemExit, Exception):
        return None

    def call(prompt: str) -> str:
        try:
            return raw._run(prompt, 'root ::= "{" .* "}"', "history.gbnf")
        finally:
            pass
    return call


def cmd_certify(args) -> int:
    """The per-version certificate, recomputed from the log rows and nothing else."""
    import json as _json

    from . import certify as cert_mod
    from .history import Store
    from .history.recorder import default_path

    path = getattr(args, "db", None) or default_path(ROOT)
    if getattr(args, "verify", ""):
        cert_path = os.path.join(ROOT, "state", "certs", f"{args.verify}.json")
        try:
            with open(cert_path, encoding="utf-8") as fh:
                cert = _json.load(fh)
        except OSError:
            print(f"مفيش شهادة بالرقم ده: {args.verify}")
            return 1
        res = cert_mod.verify_certificate(Store(path), cert)
        print(res["why"])
        print(f"الرقم في الشهادة: {res['claimed']} · المحسوب من السجل: {res['bound']}")
        print(f"بصمة السجل: {res['claimed_digest']} · المحسوبة: {res['log_digest']}")
        return 0 if res["ok"] else 1
    version = args.version or cert_mod.current_version()
    cert = cert_mod.certify(Store(path), version, target=args.target)
    out_dir = os.path.join(ROOT, "state", "certs")
    try:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, f"{cert['cert_id']}.json"), "w", encoding="utf-8") as fh:
            _json.dump(cert, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass
    if getattr(args, "json", False):
        print(_json.dumps(cert, ensure_ascii=False, indent=2))
        return 0
    print(f"الشهادة {cert['cert_id']}  ·  النسخة {cert['version']}")
    if cert["status"] == "unbounded":
        print(f"unbounded: {cert['n_executed']} خطوة متحققة، والحد لسه مش متحقق "
              f"(محتاج {cert['needed']})")
    else:
        print(f"الحد الأعلى {cert['bound']:.1%} لكل خطوة على {cert['n_executed']} خطوة "
              f"· الحالة {cert['status']}")
    ab = cert["abstention"]
    print(f"أخطاء: {cert['n_error']} · امتناع: "
          + ("غير مسجّل" if ab is None else f"{ab:.1%}"))
    t = cert["task_error_horizon"]
    if t["rate"] is None:
        print("مهمة: مش معروف")
    else:
        print(f"مهمة من {t['steps']} خطوات: {t['rate']:.1%}")
    print("مش مغطى: " + " · ".join(cert["not_covered"][:2]))
    ss = cert.get("stream_stats")
    if isinstance(ss, dict) and ss.get("attempts"):
        print(f"التيار المجمّد: {ss.get('drawn')} تدريب من {ss.get('attempts')} سحبة · "
              f"اتخطى {ss.get('skipped')} ({ss.get('skip_rate'):.1%}) · "
              f"من غير فلتر تطبيق {ss.get('unfiltered')}")
    # the loop number beside the version number, always, in one block
    loop = None
    gate_path = os.path.join(ROOT, "state", "gate.json")
    try:
        with open(gate_path, encoding="utf-8") as fh:
            loop = (_json.load(fh) or {}).get("aci")
    except (OSError, ValueError):
        loop = None
    # render_pair's first line repeats the certificate printed above; the rest is the pair
    for line in cert_mod.render_pair(cert_mod.pair(cert, loop))[1:]:
        print(line)
    print(f"للفحص: nyxel certify --verify {cert['cert_id']}")
    return 0


def cmd_history(args) -> int:
    """What happened, when, and on what screen - from the store, not from memory."""
    from .history import Store, answer
    from .history.recorder import default_path

    path = getattr(args, "db", None) or default_path(ROOT)
    if not os.path.exists(path):
        print("مفيش سجل لسه. البرنامج بيسجّل من أول تشغيل.")
        return 1
    store = Store(path)
    try:
        if args.clear:
            res = store.clear(confirm=True)
            print(f"اتمسح كل السجل. {res['bytes']} بايت فضلت.")
            return 0
        if args.error_rate:
            er = store.error_rate(app=args.question.strip())
            if not er["steps"]:
                print("مفيش خطوات اتوقعت لسه: الخريطة ماكانتش عارفة أي حاجة وقت التنفيذ.")
                return 1
            h = er["horizon"]
            h_txt = "مفتوح (مالقيناش ولا خطأ في العينة)" if h is None else str(h)
            print(f"خطأ الخطوة الواحدة p = {er['p']:.3f} من {er['steps']} خطوة "
                  f"({er['wrong']} غلط)")
            print(f"95% بين {er['low']:.3f} و {er['high']:.3f} · أفق التخطيط H* = {h_txt}")
            if er["steps"] < er["enough"]:
                print(f"لسه محتاج {er['enough'] - er['steps']} خطوة نظيفة "
                      f"علشان الرقم يبقى مضمون على مدى الوقت")
            return 0
        if args.cards:
            cards = store.cards(app=args.question.strip(), limit=args.limit)
            if not cards:
                print("مفيش بطاقات لسه. البطاقة بتتكوّن من اللي اتعمل فعلاً.")
                return 1
            for card in cards:
                last = datetime.fromtimestamp(card["last"]).strftime("%Y-%m-%d %H:%M")
                print(f"بطاقة {card['app']}  (آخر مرة {last})")
                for c in card["controls"]:
                    print(f"  {c['target'][:34]:34s} نجح {c['worked']}"
                          f" · فشل {c['failed']} · غيّر الشاشة {c['moved']}")
                if card["untried"]:
                    print(f"  ({card['untried']} عنصر اتلمس ومااشتغلش ولا مرة)")
            return 0
        if args.apps:
            rows = store.by_app(limit=args.limit)
            if not rows:
                print("مفيش تطبيقات في السجل لسه.")
                return 1
            print(f"{'التطبيق':28s} {'سجلات':>6s}  {'آخر مرة':16s}  أهم اللي عملته")
            for r in rows:
                last = datetime.fromtimestamp(r["last"]).strftime("%Y-%m-%d %H:%M")
                top = "، ".join(f"{t['action']}×{t['count']}" for t in r["top"])
                print(f"{r['app'][:28]:28s} {r['events']:6d}  {last:16s}  {top}")
            return 0
        if args.stats:
            s = store.stats()
            pol = store.policy()
            print(f"سجلات: {s.events}   شجرات مختلفة: {s.trees}   "
                  f"الشجرات اللي اتخزنت مرة واحدة: {s.dedup:.0%}")
            print(f"الحجم: {s.bytes / 1048576:.1f} ميجا من {pol['max_mb']} ميجا   "
                  f"الاحتفاظ: {pol['retention_days']} يوم")
            print(f"صور محفوظة: {s.screenshots}   خطوات غيّرت الشاشة: {s.changed}   "
                  f"فشلت: {s.failed}")
            if s.oldest:
                print("من " + datetime.fromtimestamp(s.oldest).strftime("%Y-%m-%d %H:%M")
                      + " إلى " + datetime.fromtimestamp(s.newest).strftime("%Y-%m-%d %H:%M"))
            print("كل حاجة على الجهاز ده. مفيش حاجة بتطلع منه.")
            return 0
        if not args.question:
            print('اسأل سؤال: nyxel history "عملت ايه امبارح بعد الضهر"')
            return 2
        call = None if args.no_model else _history_model()
        ans = answer(store, args.question, call=call, limit=args.limit)
        print(ans.render(limit=args.limit))
        if args.json:
            print(json.dumps(ans.to_dict(), ensure_ascii=False, indent=2))
        return 0 if ans.found else 3
    finally:
        store.close()


def cmd_apps(args) -> int:
    """What this machine can open by name: every Start Menu program, and the built-ins."""
    import json as _json

    from .launcher import BUILTINS, installed, resolve_open, start_menu_roots

    if getattr(args, "query", ""):
        print(_json.dumps(resolve_open(args.query), ensure_ascii=False, indent=1))
        return 0
    entries = installed()
    payload = {"count": len(entries),
               "roots": start_menu_roots(),
               "builtins": [b["names"][0] for b in BUILTINS],
               "programs": [{"name": e["name"], "program": e["program"]} for e in entries]}
    if getattr(args, "json", False):
        print(_json.dumps(payload, ensure_ascii=False, indent=1))
        return 0
    print(f"programs found: {len(entries)}")
    for e in entries:
        print(f"  {e['name']}  ->  {e['program']}")
    print("built in: " + "، ".join(payload["builtins"]))
    return 0


def cmd_context(args) -> int:
    """The screen context the speech layer may use: the app and the visible words.

    Small on purpose, and never in the decision path. Printed as one JSON object, or
    nothing at all when the screen cannot be read - a decoder with no context is the
    state it was in before.
    """
    from .context import as_json, from_device

    device = _make_device(args.device, os.path.join(ROOT, "out", "context"))
    ctx = from_device(device)
    out = as_json(ctx)
    if out:
        print(out)
    return 0 if ctx is not None else 1


def cmd_gate(args) -> int:
    """The execute/ask/refuse gate: what it would let run, and on what evidence."""
    from .gate import RiskGate
    from .history import Store
    from .history.recorder import default_path

    path = os.path.join(ROOT, "state", "gate.json")
    db = getattr(args, "db", None) or default_path(ROOT)
    gate = RiskGate.load(path)
    if args.target:
        gate.calibration.target_level = args.target
    if args.confidence:
        gate.calibration.confidence_level = args.confidence
    if args.calibrate:
        if not os.path.exists(db):
            print("مفيش سجل أتعلم منه: شغّل شوية الأول.")
            return 1
        store = Store(db)
        try:
            cal = gate.calibrate_from_history(store, app=args.app or "")
        finally:
            store.close()
        gate.save(path)
        if cal.ok:
            print(f"اتعايرت على {cal.samples} قرار متحقق. العتبة {cal.threshold:.2f}. "
                  f"الضمان: أقل من {cal.target_level:.0%} من اللي بيتنفذ يطلع غلط، "
                  f"بثقة {cal.confidence_level:.0%}.")
        else:
            print(f"مش هعاير: {cal.note}")
            print(f"لقيت {cal.samples} قرار متحقق.")
        return 0 if cal.ok else 2
    st = gate.status()
    print(f"الحالة: {'معاير' if st['calibrated'] else 'مش معاير'} · {st['decides']}")
    if st["calibrated"]:
        print(f"العتبة {st['threshold']:.2f} · عينات {st['samples']} · "
              f"الهدف {st['target_level']:.0%} · الثقة {st['confidence_level']:.0%}")
    if st.get("note"):
        print("ملاحظة: " + st["note"])
    return 0


def cmd_overnight(args) -> int:
    """The night shift: practise alone, refuse anything that changes the world, and
    leave one short block for the morning."""
    from . import graph as graph_mod
    from . import overnight as night
    from .history import open_recorder

    if args.stop_now:
        print("هيوقف بعد التدريب اللي هو فيه: " + night.ask_to_stop(ROOT))
        return 0
    state = os.path.join(ROOT, "state", "overnight")
    os.makedirs(state, exist_ok=True)
    if args.status:
        latest = sorted(os.listdir(state)) if os.path.isdir(state) else []
        reports = [f for f in latest if f.endswith(".json")]
        if not reports:
            print("مفيش ليلة اتسجلت لسه.")
            return 1
        rep = night.read_report(os.path.join(state, reports[-1]))
        print(rep.summary() if rep else "التقرير مش مقروء")
        return 0

    out = args.out or os.path.join(ROOT, "out", "overnight")
    os.makedirs(out, exist_ok=True)
    device = _make_device(args.device, out)
    raw, info = _planner(MODEL_DIR, args.threads or info_threads(),
                         server=getattr(args, "server", False))
    graph = graph_mod.Graph(paths.graph_path(ROOT))
    if not graph.states:
        print("الخريطة فاضية: شغّل مهمة واحدة الأول علشان أعرف أبلكيشنز إيه أصلاً")
        return 2
    night.clear_stop(ROOT)
    cfg = night.NightConfig(minutes=args.minutes, max_drills=args.drills, seed=args.seed,
                            round_size=args.round_size, max_steps=args.max_steps,
                            stop_file=night.stop_file(ROOT))
    recorder = open_recorder(ROOT, device=getattr(device, "kind", args.device),
                             model=os.path.basename(getattr(raw.cfg, "model_path", "")),
                             enabled=not getattr(args, "no_history", False))
    print(f"الليلة: {cfg.minutes:.0f} دقيقة، والحد {cfg.max_drills} تدريب. "
          f"للإيقاف: nyxel overnight --stop-now")
    try:
        from .gate import RiskGate
        gate = RiskGate.load(os.path.join(ROOT, "state", "gate.json"))
        from . import certify as certify_mod
        cfg.version = certify_mod.current_version(
            os.path.basename(getattr(raw.cfg, "model_path", "")), graph)
        report = night.run_night(device, raw, graph, cfg, recorder=recorder, log=print,
                                 gate=gate)
    finally:
        if hasattr(raw, "close"):
            raw.close()
        recorder.close()
        graph.save()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = night.write_report(report, os.path.join(state, f"{stamp}.json"))
    print()
    print(report.summary())
    print(f"التقرير: {path}")
    return 0


def cmd_practice(args) -> int:
    """Practise getting to the screens the map says are reachable from here.

    No map walk: the drills run with the map switched off, so what is measured is
    whether the agent can work the screen out, not whether it remembers. The
    drills that fail are printed first, because those are the next round.
    """
    from . import graph as graph_mod
    from .curriculum import drills_from_graph, next_round, practice, score

    out = args.out or os.path.join(ROOT, "out", "practice")
    os.makedirs(out, exist_ok=True)
    device = _make_device(args.device, out)
    graph = graph_mod.Graph(paths.graph_path(ROOT))
    here = device.screen()
    here_fp = graph_mod.fingerprint(here)
    drills = [d for d in drills_from_graph(graph, limit=max(1, args.drills))
              if d.start == here_fp]
    if not drills:
        print("مفيش حاجة أتمرن عليها من الشاشة دي لسه: شغّل مهمة الأول علشان الخريطة تتعلم")
        return 2
    raw, info = _planner(MODEL_DIR, args.threads or info_threads(),
                         server=getattr(args, "server", False))
    from .history import RecordingExecutor, open_recorder
    recorder = open_recorder(ROOT, device=getattr(device, "kind", args.device),
                             model=os.path.basename(getattr(raw.cfg, "model_path", "")),
                             enabled=not getattr(args, "no_history", False))

    from .gate import RiskGate
    gate = RiskGate.load(os.path.join(ROOT, "state", "gate.json"))

    def run_drill(d):
        from . import certify as certify_mod
        executor = RecordingExecutor(graph_mod.DeviceExecutor(device, back_limit=6),
                                     device, recorder, kind="practice",
                                     predict=graph.predict,
                                     version=certify_mod.current_version(
                                         os.path.basename(getattr(raw.cfg, "model_path", "")),
                                         graph))
        executor.replay([], d.start)          # put the screen back before every drill
        def goal(scr):
            return graph_mod.fingerprint(scr) == d.goal, "وصلت للشاشة اللي فيها " + "، ".join(d.goal_labels[:2])
        def heuristic(task, scr, keys):
            act = raw.plan(task, scr, [])
            pick = graph_mod.action_key(act, scr)
            return ([pick] if pick in keys else []) + [k for k in keys if k != pick]
        return graph_mod.Searcher(graph, executor, goal, heuristic, max_steps=args.max_steps,
                                  use_map=False, gate=gate).run(device.screen(), d.task)

    rows = practice(drills, run_drill)
    recorder.close()
    if hasattr(raw, "close"):
        raw.close()
    sc = score(rows)
    print(f"\nتمرنت على {sc['drills']} حاجة، نجحت {sc['passed']} وفشلت {sc['failed']}.")
    for r in rows:
        mark = "تم" if r["ok"] else "لأ"
        print(f"  {mark}  {r['task']}  ({r['steps']} خطوة، {r['seconds']} ث)"
              + (f"  وقفت عند: {r['stuck_at']}" if not r["ok"] else ""))
    nxt = next_round(rows, drills, limit=args.drills)
    if nxt:
        print("الجولة اللي بعدها: " + " | ".join(d.task for d in nxt[:4]))
    with open(os.path.join(out, "practice.json"), "w", encoding="utf-8") as fh:
        json.dump({"score": sc, "rows": rows,
                   "next": [d.to_dict() for d in nxt]}, fh, ensure_ascii=False, indent=1)
    print(f"log: {os.path.join(out, 'practice.json')}")
    return 0 if sc["failed"] == 0 else 1


def cmd_demo(args) -> int:
    """Record the demonstration: launch, read, type, save, prove it on disk."""
    from .showcase import run as run_demo

    out = args.out or os.path.join(LOG_DIR, f"demo-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    return run_demo(out)


def cmd_selftest(args) -> int:
    from .selftest import run_selftest
    return run_selftest(args.out)


def cmd_files(args) -> int:
    from .files import apply_sort, plan_sort, search
    if args.action == "sort":
        plan = plan_sort(args.folder, recursive=args.recursive)
        print(json.dumps({"files": len(plan), "by_category": plan.by_category(),
                          "skipped": len(plan.skipped)}, ensure_ascii=False, indent=2))
        for m in plan.moves[:40]:
            print(f"  {os.path.basename(m.src):40s} -> {os.path.relpath(m.dst, plan.root)}")
        if not plan.moves:
            print("nothing to sort")
            return 0
        if not args.yes:
            print("\nهذا عرض فقط. أضف --yes لتنفيذ النقل. لا شيء اتحذف ولا اتحرك.")
            return 0
        out = apply_sort(plan, dry_run=False)
        print(json.dumps({"moved": len(out["moved"]), "failed": out["failed"]}, ensure_ascii=False))
        return 0
    hits = search(args.folder, args.query, content=args.content, limit=args.limit)
    print(json.dumps([{"file": h.name, "where": h.where, "path": h.path, "line": h.line}
                      for h in hits], ensure_ascii=False, indent=2))
    return 0 if hits else 1


def cmd_recipe(args) -> int:
    from .recipes import Recipe, replay
    if args.action == "list":
        folder = args.folder
        if not os.path.isdir(folder):
            print("no recipes folder yet")
            return 0
        for name in sorted(os.listdir(folder)):
            if name.endswith(".json"):
                r = Recipe.load(os.path.join(folder, name))
                print(f"{name:32s} {len(r.steps)} steps  {r.task[:50]}")
        return 0
    if args.action == "show":
        r = Recipe.load(args.path)
        print(json.dumps(r.to_dict(), ensure_ascii=False, indent=2))
        return 0
    # run
    r = Recipe.load(args.path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = os.path.join(LOG_DIR, f"recipe-{stamp}")
    os.makedirs(out_dir, exist_ok=True)
    dev = _make_device(args.device, out_dir)
    mode = MODE_DRYRUN if args.dry_run else (MODE_TRUSTED if args.yes else MODE_CONFIRM)
    guard = SafetyPolicy(mode=mode, confirmer=_confirm_dialog,
                         log_path=paths.run_log(out_dir))
    out = replay(r, dev, dry_run=args.dry_run, guard=guard)
    print(json.dumps(out.to_dict(), ensure_ascii=False, indent=2))
    return 0 if out.ok else 1


def cmd_market(args) -> int:
    from . import market
    from .recipes import Recipe
    folder = args.folder or os.path.join(ROOT, "recipes")
    if args.action == "list":
        rows = market.library(folder)
        if not rows:
            print("مفيش وصفات مثبتة")
            return 0
        for r in rows:
            state = "" if r["ok"] else "  (ملف مش سليم)"
            print(f"{r['name']:32s} {r['steps']} خطوة  {r['task'][:40]}{state}")
        return 0
    if args.action == "pack":
        if not args.path:
            print("قولي ملف الوصفة اللي أحمّله")
            return 2
        recipe = Recipe.load(args.path)
        out = args.out or os.path.join(os.path.expanduser("~"), "Desktop",
                                       f"{recipe.name}.aphone-recipe.json")
        path = market.write(recipe, out, args.author)
        print(f"اتحزمت في: {path}")
        print("البصمة بتبيّن إن الملف ما اتغيرش، مش بتثبت مين عمله.")
        return 0
    if args.action == "show":
        try:
            recipe, report = market.read(args.path, allow_dangerous=True)
        except market.BundleError as exc:
            print(str(exc))
            return 1
        print(json.dumps({"recipe": recipe.to_dict(), "report": report},
                         ensure_ascii=False, indent=2))
        return 0
    # install
    try:
        recipe, report = market.read(args.path, allow_dangerous=args.allow_dangerous)
    except market.BundleError as exc:
        print(str(exc))
        return 1
    if report["dangerous"] and not args.yes:
        print("الوصفة فيها خطوات خطيرة:")
        for d in report["dangerous"]:
            print(f"  خطوة {d['step']}: {d['category']} ({d['word']})")
        print("لو موافق على الخطوات دي اكتب --yes")
        return 2
    path = market.install(recipe, folder)
    print(f"اتثبتت: {path}")
    print(f"كاتبها بيقول إنه: {report['author_claim'] or 'من غير اسم'}")
    print(report["trust"])
    return 0


def cmd_lab(args) -> int:
    from .lab.runner import run_all, write_report
    layers = [args.layer] if args.layer else None
    rep = run_all(layers, with_coverage=not args.no_coverage)
    out = args.out or os.path.join(ROOT, "logs", f"lab-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    md, js = write_report(rep, out)
    for l in rep.layers:
        mark = "ok  " if l.ok else "FAIL"
        print(f"  {mark} {l.name:12s} {l.passed}/{l.checks}  {l.seconds:5.1f}s")
        for f in l.failures:
            print(f"       - {f.splitlines()[0][:160]}")
    print(f"\n{'PASS' if rep.ok else 'FAIL'}  {rep.seconds:.1f}s")
    print(f"report: {md}")
    print(f"json:   {js}")
    return 0 if rep.ok else 1


def cmd_report(args) -> int:
    from .report import build_report, render_arabic
    from .securelog import SecureLog
    path = args.log or paths.audit_log(ROOT)
    if not os.path.exists(path):
        print("مفيش سجل لسه. البرنامج ماشتغلش ولا مرة.")
        return 0
    # Windows: encrypted with DPAPI. Anywhere else: this is a dev machine.
    log = SecureLog(path) if os.name == "nt" else SecureLog(path, allow_plaintext=True)
    recs = log.read_all()
    rep = build_report(recs, args.day or None)
    print(render_arabic(rep))
    if args.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    return 0


def cmd_job(args) -> int:
    from .jobs import Job, JobStore, install_task, next_fire, run_job, schtasks_delete
    store = JobStore(os.path.join(ROOT, "jobs"))
    if args.action == "list":
        jobs = store.list()
        if not jobs:
            print("مفيش مهام مجدولة.")
            return 0
        for j in jobs:
            nxt = next_fire(j.schedule).strftime("%Y-%m-%d %H:%M")
            print(f"{j.job_id:16s} {j.name[:28]:28s} {nxt}  آخر نتيجة: {j.last_result or '-'}")
        return 0
    if args.action == "add":
        job = Job(job_id=args.id, name=args.name or args.id, recipe=args.recipe,
                  schedule={"kind": "daily", "at": args.at} if args.at else
                           {"kind": "interval", "minutes": args.every},
                  mode=MODE_DRYRUN if args.dry_run else MODE_CONFIRM)
        store.save(job)
        exe = os.path.abspath(sys.argv[0])
        info = install_task(exe, job, dry_run=args.no_install)
        print(json.dumps({"saved": job.job_id, "install": info}, ensure_ascii=False, indent=2))
        return 0 if info.get("installed") or args.no_install else 1
    if args.action == "remove":
        info = install_task(os.path.abspath(sys.argv[0]), store.load(args.id), dry_run=True)
        cmd = schtasks_delete(args.id)
        print(json.dumps({"task_to_delete": cmd}, ensure_ascii=False))
        try:
            os.remove(store.path(args.id))
        except OSError:
            pass
        return 0
    # run: this is what schtasks calls
    job = store.load(args.id)
    out_dir = os.path.join(LOG_DIR, f"job-{job.job_id}-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(out_dir, exist_ok=True)
    dev = _make_device(job.device, out_dir)
    out = run_job(job, dev, store)
    print(json.dumps(out.to_dict(), ensure_ascii=False, indent=2))
    return 0 if out.ok else 1


def cmd_voice(args) -> int:
    from .voice import Speaker, voice_status
    st = voice_status(os.path.join(ROOT, "models"))
    print(json.dumps(st, ensure_ascii=True, indent=2))
    if args.say:
        sp = Speaker(log_path=os.path.join(ROOT, "logs", "voice.jsonl"))
        ok = sp.speak(args.say)
        print("spoken" if ok else f"could not speak: {sp.error}")
        return 0 if ok else 1
    return 0


def cmd_listen(args) -> int:
    """Open the microphone, close a sentence on silence, and say what it heard."""
    from . import mic
    ok, why = mic.device_available()
    if not ok:
        print(f"مفيش ميكروفون أقدر أفتحه: {why}")
        print(json.dumps({"mic": why, "sentences": []}, ensure_ascii=False))
        return 1
    try:
        out = mic.listen_once(seconds=args.seconds, mode=args.mode, wake=args.wake)
    except mic.MicUnavailable as exc:
        print(f"مفيش ميكروفون: {exc}")
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    for item in out["sentences"]:
        said = item.get("transcript") or item.get("transcribe_error") or ""
        print(f"جملة {item['seconds']} ثانية ({item['closed_by']}): {said}")
    return 0 if out["count"] else 2


def cmd_install(args) -> int:
    from .setup import install
    return install(ROOT, force=args.force, ask=not getattr(args, "yes", False))


# --------------------------------------------------------------- corrections
def _corrections_path() -> str:
    return os.path.join(ROOT, "corrections.json")


def cmd_corrections(args) -> int:
    from .corrections import CorrectionStore
    store = CorrectionStore(_corrections_path())
    if args.action == "list":
        rows = store.describe()
        if not rows:
            print("مفيش حاجة اتعلّمتها لسه.")
            return 0
        print("الحاجات اللي اتعلّمتها منك:")
        for row in rows:
            print("  " + row)
        return 0
    if args.action == "forget":
        if not args.number:
            print("اكتب رقم الحاجة اللي عايز تمسحها: aphone corrections forget 2")
            return 2
        print("اتمسحت." if store.forget(args.number) else "مفيش حاجة بالرقم ده.")
        return 0
    if args.action == "clear":
        n = store.clear()
        print(f"اتمسح {n} تصحيح." if n else "مفيش حاجة تتمسح.")
        return 0
    print("استخدم: list أو forget أو clear")
    return 2


# ---------------------------------------------------------------------- lock
def _lock_path() -> str:
    return os.path.join(ROOT, "lock.json")


def cmd_lock(args) -> int:
    from . import lockscreen
    path = _lock_path()
    if args.action == "status":
        st = lockscreen.status(path)
        if not st.get("has_pin"):
            print("مفيش قفل متسجل. البرنامج بيفتح على طول.")
        else:
            print(f"القفل شغال. محاولات غلط: {st.get('failures', 0)}. "
                  f"مقفول دلوقتي: {'أيوه' if st.get('locked') else 'لأ'}")
        return 0
    if args.action == "set":
        import getpass
        pin = getpass.getpass("اكتب رقم سري (٤ أرقام على الأقل): ")
        again = getpass.getpass("اكتبه تاني: ")
        if pin != again:
            print("الرقمين مش زي بعض.")
            return 2
        lockscreen.set_pin(path, pin)
        print("اتحفظ. الرقم متشفر، محدش يقدر يقراه.")
        return 0
    if args.action == "unlock":
        import getpass
        pin = getpass.getpass("الرقم السري: ")
        if lockscreen.verify(path, pin):
            print("فتح.")
            return 0
        print("الرقم غلط.")
        return 1
    print("استخدم: status أو set أو unlock")
    return 2


# ---------------------------------------------------------------------- link
def _devices_path() -> str:
    return os.path.join(ROOT, "link", "devices.json")


def _load_devices():
    from .link import Device
    try:
        with open(_devices_path(), "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    out = {}
    for row in raw.get("devices") or []:
        try:
            out[row["device_id"]] = Device(**row)
        except (KeyError, TypeError):
            continue
    return out


def _save_devices(devices) -> None:
    path = _devices_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"devices": [d.__dict__ for d in devices.values()]}, fh, ensure_ascii=False)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def cmd_link(args) -> int:
    from .link import CODE_TTL, LinkGuard, Pairing, is_lan
    from .linkserver import LinkServer, _local_addresses

    guard = LinkGuard(_load_devices(), log=lambda rec: None)

    if args.action == "status":
        addrs = [a for a in _local_addresses() if is_lan(a)]
        print("الشبكة المحلية: " + (", ".join(addrs) if addrs else "مفيش"))
        if not guard.devices:
            print("مفيش موبايل مربوط.")
        for d in guard.devices.values():
            when = datetime.fromtimestamp(d.paired_at).strftime("%Y-%m-%d %H:%M")
            print(f"  {d.name or d.device_id[:12]}  اتصل في {when}")
        print("البورت: 47321 (محلي بس، مش مفتوح على الإنترنت)")
        return 0

    if args.action == "inbox":
        from .bridge import RequestQueue
        q = RequestQueue(os.path.join(ROOT, "link", "requests.json"))
        waiting = q.waiting()
        if not waiting:
            print("مفيش طلبات من الموبايل.")
            return 0
        print("طلبات الموبايل المستنية:")
        for r in waiting:
            print(f"  {r.req_id}: {r.task}")
        print("\nعشان تنفّذ طلب: aphone link accept <رقمه>")
        return 0

    if args.action == "accept":
        from .bridge import RequestQueue
        q = RequestQueue(os.path.join(ROOT, "link", "requests.json"))
        req = q.take(args.device)
        if req is None:
            print("مفيش طلب بالرقم ده، أو اتنفذ خلاص.")
            return 1
        print(f"هنفّذ طلب الموبايل: {req.task}")
        args.task = req.task
        return cmd_run(args)

    if args.action == "unpair":
        if not args.device:
            print("اكتب اسم الجهاز أو أول حروفه.")
            return 2
        hit = [k for k, d in guard.devices.items()
               if k == args.device or k.startswith(args.device) or d.name == args.device]
        if not hit:
            print("مفيش جهاز بالاسم ده.")
            return 1
        for k in hit:
            guard.unpaired(k)
        _save_devices(guard.devices)
        print("اتفصل.")
        return 0

    if args.action == "pair":
        pairing = Pairing.new()
        server = LinkServer(guard, host=args.host or None, port=args.port)
        server.pairing = pairing
        host, port = server.start()
        print(f"افتح البرنامج على الموبايل واكتب الكود: {pairing.code}")
        print(f"العنوان على الشبكة: {host}:{port}")
        print(f"الكود صالح {int(CODE_TTL)} ثانية.")
        print("مستني الموبايل... (Ctrl+C للخروج)")
        try:
            deadline = time.time() + args.wait
            while time.time() < deadline and not guard.devices:
                time.sleep(0.3)
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
        if guard.devices:
            _save_devices(guard.devices)
            d = list(guard.devices.values())[-1]
            print(f"اتربط: {d.name or d.device_id[:12]}")
            return 0
        print("محدش اتصل. الكود اتقفل، جرب تاني.")
        return 1

    if args.action == "serve":
        from .bridge import make_handler
        server = LinkServer(guard, handler=make_handler(ROOT, LOG_DIR), host=args.host or None,
                            port=args.port)
        host, port = server.start()
        print(f"شغال على {host}:{port} - محلي بس. Ctrl+C للخروج.")
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
        return 0
    print("استخدم: status أو pair أو serve أو unpair")
    return 2


# -------------------------------------------------------------------- spatial
def cmd_spatial(args) -> int:
    from .spatial import SpatialCache
    cache = SpatialCache(os.path.join(ROOT, "spatial.json"))
    if args.action == "list":
        entries = getattr(cache, "entries", {}) or {}
        if not entries:
            print("الذاكرة المكانية فاضية.")
            return 0
        for _k, v in list(entries.items())[:20]:
            print(f"  {str(v.get('task', ''))[:40]:40s} خطوة {v.get('step')} → "
                  f"{v.get('action')} (استخدمت {v.get('used', 0)})")
        return 0
    if args.action == "clear":
        n = cache.clear()
        print(f"اتمسح {n} مدخل." if n else "كانت فاضية.")
        return 0
    print("استخدم: list أو clear")
    return 2



def cmd_plan(args) -> int:
    from . import plan as plan_mod
    from .corrections import CorrectionStore
    store = CorrectionStore(_corrections_path())
    p = plan_mod.make(args.task, store=store)
    if args.fix and args.text:
        out = plan_mod.correct(p, args.fix, args.text, store=store)
        if not out["ok"]:
            print(out["reason"])
            return 2
    print(plan_mod.render(p))
    if args.json:
        print(json.dumps(p.to_json(), ensure_ascii=False, indent=2))
    if args.run:
        print("\n(التنفيذ نفسه لسه مش من هنا: الخطة بتتعرض قبل أي حركة)")
    return 0



def cmd_dataset(args) -> int:
    from . import dataset
    if args.action == "build":
        paths = args.trace or []
        if not paths:
            import glob
            paths = sorted(glob.glob(os.path.join(ROOT, "out", "*", "trace.json")))
        out_dir = args.out or os.path.join(ROOT, "out", "dataset")
        man = dataset.build(paths, out_dir)
        print(f"طلع {man['examples']} مثال: {man['train']} للتدريب و{man['eval']} للامتحان.")
        print(f"مكانهم: {out_dir}")
        print("ملاحظة: ده تجهيز بيانات بس. مفيش موديل اتدرب على الكلام ده.")
        if args.json:
            print(json.dumps(man, ensure_ascii=False, indent=2))
        return 0
    if args.action == "score":
        if not args.predictions or not args.eval:
            print("محتاج --predictions و--eval")
            return 2
        out = dataset.score(args.predictions, args.eval)
        print(f"اتقارن {out['compared']} مثال، صح {out['right']}، الدقة {out['accuracy']}")
        return 0
    print("استخدم: build أو score")
    return 2



def cmd_teach(args) -> int:
    from . import teach
    trace = args.trace
    if not trace:
        import glob
        found = sorted(glob.glob(os.path.join(LOG_DIR, "*", "trace.json")))
        if not found:
            print("مفيش تشغيل محفوظ أعمل منه درس. شغّل مهمة الأول.")
            return 2
        trace = found[-1]
    out_dir = args.out or os.path.join(ROOT, "out", "teach")
    out = teach.make(trace, out_dir)
    print(f"الدرس اتعمل: {out['frames']} خطوة")
    vid = out["video"]
    if vid.get("ok"):
        print(f"الفيديو: {vid['path']} ({vid.get('seconds')} ثانية)")
    else:
        print(f"الفيديو مطلعش: {vid.get('reason')}")
    if not out["voice"].get("ok"):
        print(f"ملاحظة: الدرس من غير صوت - {out['voice'].get('reason')}")
    else:
        print("الصوت اتولد من صوت ويندوز العربي.")
    for i, step in enumerate(out["lesson"]["steps"], 1):
        print(f"  {i}. {step['sentence']}")
    return 0 if vid.get("ok") else 1


def _utf8_console() -> None:
    """Arabic on a Windows console: cp1252 cannot encode it, and the program is
    Arabic first. Set the streams once, before any output."""
    import sys as _sys
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _ignore_stray_interrupts() -> bool:
    """Honour APHONE_IGNORE_SIGINT, which only CI sets.

    The windows runner delivers console interrupts nobody asked for - one landed inside
    tkinter.Tk() during the lab, killed the process before it wrote its report, and the
    verdict step then reported "no lab report was written". A real user pressing ctrl+c
    is unaffected: the variable is not set on their machine.
    """
    if not os.environ.get("APHONE_IGNORE_SIGINT"):
        return False
    try:
        import signal
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        return True
    except Exception:
        return False


# The two orders the window is photographed running: one that really works on a
# Windows machine, and one that really fails because there is no such program.
DEFAULT_UI_TASKS = ("افتح المفكرة", "افتح زيبرا فانتازي")


def cmd_ui(args) -> int:
    """The window: one order, the steps as they happen, and what this machine can do.

    The same engine as `run`. Typed Arabic is the working path and is always on
    screen; the microphone is drawn as the machine really reports it, so the
    button never claims to be listening when nothing is.
    """
    try:
        from . import ui
        from .ui_engine import Engine, machine_status
    except Exception as exc:                      # PySide6 is not installed
        say("the window needs PySide6. Install it with:")
        say("    python -m pip install PySide6-Essentials")
        say(f"{type(exc).__name__}: {exc}")
        return 1

    status = machine_status()
    print(json.dumps(status, ensure_ascii=True, indent=2), flush=True)
    engine = Engine()

    if args.shots:
        tasks = [t for t in (args.task or []) if t.strip()] or list(DEFAULT_UI_TASKS)
        made = ui.run_shots(engine, status, args.shots, tasks=tasks)
        for path in made:
            print(path, flush=True)
        return 0 if made else 1

    app = ui.build_app([sys.argv[0]])
    win = ui.open_window(engine, status)
    win.resize(args.width, args.height)
    return int(app.exec())


def cmd_guard_proof(args) -> int:
    """The guard's own claims, in whichever voice mode this build has."""
    from .proof_guard import main as guard_main

    return guard_main(args.out)


def cmd_live_proof(args) -> int:
    """What the live microphone measures: endpoint delay, decode time, and the long sentence."""
    from .proof_live import main as run
    return run(args.out)


def cmd_window_proof(args) -> int:
    """The window on a machine with no planner model, and no download either."""
    from .proof_window import main as window_main

    return window_main(args.out)


def cmd_voice_proof(args) -> int:
    """The whole recorded proof, from whichever build this is."""
    from .proof_video import main as proof_main

    return proof_main(args.out)


def cmd_answers(args) -> int:
    """The small yes/no model, on the clips named, from whichever build this is.

    This is here so the frozen build can be asked the same question as the source tree:
    does the packaged copy have its model, and does it answer the same numbers? A build
    that cannot load the model says so and exits non-zero rather than quietly falling
    back to the word list.
    """
    from . import answers_model

    if not answers_model.available():
        print("no answer model in this build: %s" % (answers_model._model_dir() or "not found"))
        return 2
    print("model", answers_model._model_dir(), "T_YES", answers_model.T_YES,
          "T_NO", answers_model.T_NO, "TEMP", answers_model.TEMP)
    for clip in args.clips:
        p = answers_model.read(clip)
        if p is None:
            print("%-40s unreadable" % clip)
            return 2
        print("%-40s p(yes)=%.4f %s" % (clip, p, "accepted" if p >= answers_model.T_YES else "refused"))
    return 0


def main(argv: list[str] | None = None) -> int:
    _ignore_stray_interrupts()
    # First statement, before argparse can print anything: the frozen build on a
    # Windows console is cp1252 until this runs, and the first Arabic character
    # kills it. It was defined and never called, which is how the frozen selftest
    # died on its own first line.
    _utf8_console()
    # and nothing non-ASCII may reach the console at all: cmd mangles Arabic, and the
    # file names taught us that the hard way. The net records what it had to change, so a
    # line nobody translated fails the suite instead of reaching his screen as mojibake.
    from .console import install_filter
    install_filter()
    ap = argparse.ArgumentParser(prog="nyxel", description="Nyxel - local Arabic computer agent, offline")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("doctor", help="show hardware and chosen model")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("run", help="run one task")
    p.add_argument("task", help="what to do, in Arabic or English")
    p.add_argument("--message", default="", help="exact text to type or send")
    p.add_argument("--contact", default="", help="who to send it to")
    p.add_argument("--device", default="windows",
                   choices=["windows", "android", "helper", "sim"])
    p.add_argument("--dry-run", action="store_true", help="stop before anything destructive")
    p.add_argument("--yes", action="store_true", help="do not ask before destructive steps")
    p.add_argument("--threads", type=int, default=0)
    p.add_argument("--max-steps", type=int, default=14)
    p.add_argument("--no-command", action="store_true", help="never use a direct command, always the screen")
    p.add_argument("--no-retrieval", action="store_true", help="send the whole tree, no slicing")
    p.add_argument("--search", action="store_true",
                   help="treat the task as a search over screen states instead of a straight line")
    p.add_argument("--server", action="store_true",
                   help="keep one warm model on localhost instead of a process per decision")
    p.add_argument("--no-history", action="store_true",
                   help="do not write this run into the local history")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("history", help="what happened, when, and on what screen")
    c = sub.add_parser("certify", help="the per-version error bound, from the log alone")
    c.add_argument("--version", default="", help="which build (default: this one)")
    c.add_argument("--target", type=float, default=0.05, help="the per-action error budget")
    c.add_argument("--verify", default="", help="recompute a certificate by its id")
    c.add_argument("--db", default="")
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_certify)
    p.add_argument("question", nargs="?", default="", help='the question, in Arabic or English')
    p.add_argument("--stats", action="store_true", help="how much is stored, and the policy")
    p.add_argument("--apps", action="store_true", help="one line per app: how much, when, what for")
    p.add_argument("--error-rate", dest="error_rate", action="store_true",
                   help="p: how often the map predicted the wrong next screen")
    p.add_argument("--cards", action="store_true",
                   help="per app: which controls worked, in the screen's own words")
    p.add_argument("--clear", action="store_true", help="delete everything")
    p.add_argument("--db", default="", help="a different store (for a test)")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--no-model", action="store_true", help="read the sentence without the model")
    p.add_argument("--json", action="store_true", help="the rows, machine readable")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("context", help="the app and visible words, for the speech decoder")
    p.add_argument("--device", default="windows", choices=["windows", "android", "helper", "sim"])
    p.set_defaults(func=cmd_context)

    p = sub.add_parser("apps", help="what this machine can open by name")
    p.add_argument("--list", action="store_true", help="every program found, and the built-ins")
    p.add_argument("--query", default="", help="what a sentence like 'افتح X' resolves to")
    p.add_argument("--json", action="store_true", help="the list, machine readable")
    p.set_defaults(func=cmd_apps)

    p = sub.add_parser("gate", help="what the agent would run on its own, and on what evidence")
    p.add_argument("--calibrate", action="store_true", help="fit the threshold on the history")
    p.add_argument("--target", type=float, default=0.0, help="the most wrong steps allowed, e.g. 0.05")
    p.add_argument("--confidence", type=float, default=0.0)
    p.add_argument("--app", default="", help="calibrate on one app")
    p.add_argument("--db", default="")
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("overnight", help="practise alone at night and report in the morning")
    p.add_argument("--minutes", type=float, default=480.0, help="how long it may run")
    p.add_argument("--drills", type=int, default=400, help="the most drills in one night")
    p.add_argument("--round-size", type=int, default=8)
    p.add_argument("--max-steps", type=int, default=6)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--device", default="windows", choices=["windows", "android", "helper", "sim"])
    p.add_argument("--threads", type=int, default=0)
    p.add_argument("--server", action="store_true")
    p.add_argument("--out", default="")
    p.add_argument("--stop-now", action="store_true", help="stop the running night after this drill")
    p.add_argument("--status", action="store_true", help="the last night's block")
    p.add_argument("--no-history", action="store_true")
    p.set_defaults(func=cmd_overnight)

    p = sub.add_parser("practice", help="practise getting to the screens the agent already knows")
    p.add_argument("--drills", type=int, default=6)
    p.add_argument("--device", default="sim", choices=["windows", "android", "helper", "sim"])
    p.add_argument("--threads", type=int, default=0)
    p.add_argument("--max-steps", type=int, default=10)
    p.add_argument("--out", default="")
    p.add_argument("--server", action="store_true")
    p.add_argument("--no-history", action="store_true")
    p.set_defaults(func=cmd_practice)

    p = sub.add_parser("demo", help="record a demonstration of the whole chain")
    p.add_argument("--out", default="", help="where to write the pictures and the page")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("selftest", help="check this machine and write a zip to send back")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_selftest)

    p = sub.add_parser("files", help="sort a folder or find a file")
    p.add_argument("action", choices=["sort", "find"])
    p.add_argument("folder", help="which folder")
    p.add_argument("query", nargs="?", default="", help="what to look for")
    p.add_argument("--content", action="store_true", help="also search inside files")
    p.add_argument("--recursive", action="store_true")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--yes", action="store_true", help="actually move the files")
    p.set_defaults(func=cmd_files)

    p = sub.add_parser("recipe", help="run a recorded recipe")
    p.add_argument("action", choices=["list", "show", "run"])
    p.add_argument("path", nargs="?", default="", help="recipe file")
    p.add_argument("--folder", default=os.path.join(ROOT, "recipes"))
    p.add_argument("--device", default="windows",
                   choices=["windows", "android", "helper", "sim"])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_recipe)

    p = sub.add_parser("market", help="recipe bundles you can hand to someone")
    p.add_argument("action", choices=["list", "pack", "show", "install"])
    p.add_argument("path", nargs="?", default="", help="bundle file")
    p.add_argument("--folder", default="", help="recipes folder")
    p.add_argument("--out", default="", help="where to write the bundle")
    p.add_argument("--author", default="", help="your name, as a claim")
    p.add_argument("--allow-dangerous", action="store_true",
                   help="open a bundle that contains a dangerous step")
    p.add_argument("--yes", action="store_true", help="I accept those dangerous steps")
    p.set_defaults(func=cmd_market)

    p = sub.add_parser("mic-check", help="prove this build can import sounddevice and capture")
    p.set_defaults(func=cmd_mic_check)

    p = sub.add_parser("lab", help="run every test layer and write one report")
    p.add_argument("--layer", default="", choices=["", "unit", "integration", "regression",
                                                   "adversarial", "robustness", "performance"])
    p.add_argument("--out", default="")
    p.add_argument("--no-coverage", action="store_true")
    p.set_defaults(func=cmd_lab)

    p = sub.add_parser("report", help="what actually happened today, from the log")
    p.add_argument("--day", default="", help="YYYY-MM-DD, default today")
    p.add_argument("--log", default="", help="path to the audit log")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("job", help="scheduled jobs that survive a closed window")
    p.add_argument("action", choices=["list", "add", "remove", "run"])
    p.add_argument("id", nargs="?", default="")
    p.add_argument("--recipe", default="")
    p.add_argument("--name", default="")
    p.add_argument("--at", default="", help="daily time, HH:MM")
    p.add_argument("--every", type=int, default=0, help="every N minutes")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-install", action="store_true", help="save the job without registering it")
    p.set_defaults(func=cmd_job)

    p = sub.add_parser("guard-proof", help="the guard alone, in this machine's voice mode")
    p.add_argument("out", nargs="?", default="guard-proof")
    p.set_defaults(func=cmd_guard_proof)

    p = sub.add_parser("live-proof", help="what the always-on microphone measures")
    p.add_argument("out", nargs="?", default="live-proof")
    p.set_defaults(func=cmd_live_proof)

    p = sub.add_parser("window-proof",
                       help="the window with no planner: it opens, acts, downloads nothing")
    p.add_argument("out", nargs="?", default="window-proof")
    p.set_defaults(func=cmd_window_proof)

    p = sub.add_parser("voice-proof", help="the recorded proof: his clips, the real window")
    p.add_argument("out", nargs="?", default="voice-proof")
    p.set_defaults(func=cmd_voice_proof)

    p = sub.add_parser("answers", help="what the yes/no model says about these clips")
    p.add_argument("clips", nargs="+")
    p.set_defaults(func=cmd_answers)

    p = sub.add_parser("voice", help="show what Arabic voice this machine has")
    p.add_argument("--say", default="", help="speak this text to test the speakers")
    p.set_defaults(func=cmd_voice)

    p = sub.add_parser("listen", help="open the microphone and close one sentence")
    p.add_argument("--seconds", type=float, default=8.0)
    p.add_argument("--mode", choices=["ptt", "auto"], default="ptt")
    p.add_argument("--wake", default="", help="wake phrase, only for always-listening")
    p.set_defaults(func=cmd_listen)

    p = sub.add_parser("install", help="download model and llama.cpp")
    p.add_argument("--force", action="store_true")
    # the download is a choice, and it asks with its size unless this is passed
    p.add_argument("--yes", action="store_true", help="download without asking")
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("corrections", help="what you taught the agent, and forget it")
    p.add_argument("action", choices=["list", "forget", "clear"])
    p.add_argument("number", nargs="?", type=int, default=0)
    p.set_defaults(func=cmd_corrections)

    p = sub.add_parser("lock", help="the pin that opens the program")
    p.add_argument("action", choices=["status", "set", "unlock"])
    p.set_defaults(func=cmd_lock)

    p = sub.add_parser("link", help="connect the phone to this computer on the local network")
    p.add_argument("action", choices=["status", "pair", "serve", "unpair", "inbox", "accept"])
    p.add_argument("device", nargs="?", default="")
    p.add_argument("--host", default="", help="LAN address to bind, default: pick one")
    p.add_argument("--port", type=int, default=47_321)
    p.add_argument("--wait", type=int, default=180, help="seconds to wait for the phone")
    p.set_defaults(func=cmd_link)

    p = sub.add_parser("spatial", help="what the agent remembers about where things were")
    p.add_argument("action", choices=["list", "clear"])
    p.set_defaults(func=cmd_spatial)

    p = sub.add_parser("plan", help="show what the agent intends to do, before it does it")
    p.add_argument("task", help="what you want, in your own words")
    p.add_argument("--fix", type=int, default=0, help="rewrite step number N")
    p.add_argument("--text", default="", help="the corrected words for that step")
    p.add_argument("--run", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("dataset", help="turn real runs into training data, and a held-out set")
    p.add_argument("action", choices=["build", "score"])
    p.add_argument("--trace", action="append", default=[])
    p.add_argument("--out", default="")
    p.add_argument("--predictions", default="")
    p.add_argument("--eval", default="")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_dataset)

    p = sub.add_parser("teach", help="turn the last run into a short Arabic lesson video")
    p.add_argument("--trace", default="", help="path to a run trace, default: the newest one")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_teach)

    p = sub.add_parser("ui", help="the window: one order, the steps as they happen")
    p.add_argument("task", nargs="*", help="orders to run for the pictures")
    p.add_argument("--shots", default="",
                   help="write pictures of the window's states to this folder and exit")
    p.add_argument("--width", type=int, default=1000)
    p.add_argument("--height", type=int, default=820)
    p.set_defaults(func=cmd_ui)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
