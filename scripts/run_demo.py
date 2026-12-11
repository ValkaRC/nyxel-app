#!/usr/bin/env python3
"""Run the agent against the simulated phone and save a trace."""
import argparse, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.agent import Agent
from aphone.device import SimDevice
from aphone.goals import SendMessageGoal
from aphone.planner import LocalPlanner, PlannerConfig

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MODEL = os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf")
DEFAULT_BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")

TASK = "افتح واتساب وأرسل إلى مريم رسالة."
MESSAGE = "أنا في الطريق، سأتأخر ١٠ دقائق"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default=TASK)
    ap.add_argument("--message", default=MESSAGE)
    ap.add_argument("--contact", default="مريم")
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--bin", default=DEFAULT_BIN)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--max-steps", type=int, default=14)
    a = ap.parse_args()

    dev = SimDevice(out_dir=a.out)
    planner = LocalPlanner(PlannerConfig(model_path=a.model, llama_bin=a.bin, threads=a.threads, ctx=2048))
    goal = SendMessageGoal(contact=a.contact, message=a.message)
    agent = Agent(planner, dev, a.task, a.out, max_steps=a.max_steps, message=a.message, goal=goal)
    print(f"TASK: {a.task}\nMESSAGE: {a.message}\n")
    res = agent.run()
    path = agent.save(res)
    print(f"\nsuccess={res.success} reason={res.reason} steps={len(res.steps)} {res.seconds:.1f}s -> {path}")

if __name__ == "__main__":
    main()
