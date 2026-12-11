#!/usr/bin/env python3
"""Film run: the real Qwen3-1.7B driving the Windows application double.

Every decision is the model's. The perf numbers come from llama.cpp's own
timing lines, parsed out of the same process that produced the decision.
"""
import argparse, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aphone.planner as P
from aphone.agent import Agent
from aphone.backends.windows import WindowsDevice
from aphone.goals import ContainsTextGoal
from aphone.planner import LocalPlanner, PlannerConfig
from tests.fake_windows import FakeNotepadDriver

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf")
BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")

RE_RATES = re.compile(r"Prompt:\s*([\d.]+)\s*t/s\s*\|\s*Generation:\s*([\d.]+)\s*t/s")
RE_EVAL = re.compile(r"eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*runs")

def parse_perf(text: str) -> dict:
    out = {}
    m = RE_RATES.search(text)
    if m:
        out["prompt_tok_per_s"] = float(m.group(1))
        out["gen_tok_per_s"] = float(m.group(2))
    m = RE_EVAL.search(text)
    if m:
        out["gen_ms"] = float(m.group(1)); out["gen_tokens"] = int(m.group(2))
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default="اكتب في المفكرة الجملة دي: عقد اجتماع الخميس الساعة ١٠ صباحًا")
    ap.add_argument("--message", default="عقد اجتماع الخميس الساعة ١٠ صباحًا")
    ap.add_argument("--out", default=os.path.join(HERE, "out", "windows2"))
    ap.add_argument("--threads", type=int, default=1)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    perf, orig = [], P.subprocess.run
    def rec(cmd, **kw):
        proc = orig(cmd, **kw)
        perf.append(parse_perf(proc.stdout.decode("utf-8", "replace") + "\n" +
                               proc.stderr.decode("utf-8", "replace")))
        return proc
    P.subprocess.run = rec

    drv = FakeNotepadDriver()
    dev = WindowsDevice(drv)
    planner = LocalPlanner(PlannerConfig(model_path=MODEL, llama_bin=BIN,
                                         threads=a.threads, ctx=2048, timeout=240))
    goal = ContainsTextGoal(text=a.message)
    agent = Agent(planner, dev, a.task, a.out, max_steps=8, message=a.message,
                  goal=goal, verbose=True)
    t0 = time.time()
    res = agent.run()
    path = agent.save(res, "trace.json")

    with open(path, encoding="utf-8") as fh:
        tr = json.load(fh)
    for i, s in enumerate(tr["steps"]):
        s["perf"] = perf[i] if i < len(perf) else {}
        s["decision_ms"] = round(s.get("elapsed_s", 0) * 1000)
    rates = [p["gen_tok_per_s"] for p in perf if p.get("gen_tok_per_s")]
    prates = [p["prompt_tok_per_s"] for p in perf if p.get("prompt_tok_per_s")]
    total_gen_tok = sum(p.get("gen_tokens", 0) for p in perf)
    total_gen_ms = sum(p.get("gen_ms", 0) for p in perf)
    tr["totals"] = {
        "model_calls": len(perf),
        "fallbacks": sum(1 for s in tr["steps"] if s["action"].get("source") != "model"),
        "gen_tokens": total_gen_tok,
        "gen_ms": round(total_gen_ms, 1),
        "gen_tok_per_s": round(sum(rates) / len(rates), 2) if rates else None,
        "gen_tok_per_s_range": [round(min(rates), 2), round(max(rates), 2)] if rates else None,
        "prompt_tok_per_s": round(sum(prates) / len(prates), 2) if prates else None,
        "wall_seconds": round(time.time() - t0, 1),
        "threads": a.threads,
        "model_file": os.path.basename(MODEL),
        "model_bytes": os.path.getsize(MODEL),
        "device": "windows-app double (test double, not Windows)",
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(tr, fh, ensure_ascii=False, indent=2)
    print("\nTOTALS", json.dumps(tr["totals"], ensure_ascii=False))
    print("success", res.success, "reason", res.reason, "steps", len(res.steps))
    print("doc_text:", repr(drv.doc_text))

if __name__ == "__main__":
    main()
