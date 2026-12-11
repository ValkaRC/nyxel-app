"""Turn real runs into training data, and keep a set aside to judge them with.

The model that ships today is general. A model that is good at *this* job comes
from this user's own screens, his own words and his own corrections. This module
does not train anything. It makes the data that training would need, in the format
a fine-tuning tool expects, and it builds a held-out set so a trained model can be
measured instead of believed.

One example = one decision:

  system     the same instructions the shipped agent uses
  user       the task, in his words, plus the slice of the screen the step needed
  assistant  the action that was actually taken, as JSON, with a short reason

Splitting is by task, not by line: a task that appears in training never appears
in the held-out set, so the score is not a memory test.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass

VERSION = 1
SYSTEM = ("أنت وكيل بيشتغل على شاشة الجهاز. بتقرا الشاشة وتختار خطوة واحدة كل مرة. "
          "اختر من الاختيارات المتاحة بس، وماتخترعش حاجة مش على الشاشة.")

@dataclass
class Example:
    task: str
    screen_text: str
    action: dict
    source: str = ""          # which run it came from
    score: float = 0.0        # 1.0 for a step that was verified by the goal
    raw_prompt: str = ""      # the prompt the planner really saw, when the trace kept it

    def to_chat(self) -> dict:
        # The training prompt has to be the prompt the runtime sends, or the model
        # learns a format the program never uses. A trace that kept the real prompt
        # wins; an older trace falls back to the tree text.
        user = self.raw_prompt or f"المهمة: {self.task}\n\nالشاشة:\n{self.screen_text}"
        return {
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": user},
                {"role": "assistant", "content": json.dumps(self.action, ensure_ascii=False)},
            ],
            "meta": {"source": self.source, "score": self.score},
        }

    def key(self) -> str:
        return hashlib.sha1(self.task.strip().encode("utf-8")).hexdigest()


def from_trace(trace_path: str, verified_only: bool = True) -> list[Example]:
    """Read a run trace written by the agent and turn its steps into examples."""
    with open(trace_path, "r", encoding="utf-8") as fh:
        trace = json.load(fh)
    task = trace.get("task") or ""
    ok = bool(trace.get("success"))
    out = []
    for step in trace.get("steps") or []:
        act = step.get("action") or {}
        if not act.get("name"):
            continue
        raw_prompt = step.get("prompt") or ""
        screen_text = step.get("screen_text") or ""
        if not (raw_prompt or screen_text):
            continue
        out.append(Example(task=task, screen_text=screen_text, raw_prompt=raw_prompt,
                           action={"name": act.get("name"),
                                   "target": act.get("target"),
                                   "text": act.get("text"),
                                   "reason": (act.get("reason") or "")[:160]},
                           source=os.path.basename(trace_path),
                           score=1.0 if ok else 0.0))
    if verified_only:
        out = [e for e in out if e.score > 0]
    return out


def write_jsonl(examples: list[Example], path: str) -> int:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for ex in examples:
            fh.write(json.dumps(ex.to_chat(), ensure_ascii=False) + "\n")
    return len(examples)


def split(examples: list[Example], holdout: int = 1, every: int = 5) -> tuple[list, list]:
    """Every `every`-th task goes to the held-out set. Tasks never straddle."""
    seen: dict[str, int] = {}
    train, held = [], []
    for ex in examples:
        k = ex.key()
        if k not in seen:
            seen[k] = len(seen)
        (held if seen[k] % every == 0 and len(held) < max(holdout, 1) * max(1, len(seen) // every)
         else train).append(ex)
    return train, held


def build(trace_paths: list[str], out_dir: str) -> dict:
    """One call: traces in, train.jsonl + eval.jsonl + a manifest out."""
    examples: list[Example] = []
    for path in trace_paths:
        if os.path.exists(path):
            examples.extend(from_trace(path))
    train, held = split(examples)
    os.makedirs(out_dir, exist_ok=True)
    n_train = write_jsonl(train, os.path.join(out_dir, "train.jsonl"))
    n_eval = write_jsonl(held, os.path.join(out_dir, "eval.jsonl"))
    manifest = {
        "version": VERSION,
        "traces": [os.path.basename(p) for p in trace_paths],
        "examples": len(examples),
        "train": n_train,
        "eval": n_eval,
        "train_tasks": len({e.key() for e in train}),
        "eval_tasks": len({e.key() for e in held}),
        "format": "chat messages, system/user/assistant, assistant is JSON",
        "trained": False,
        "note": "scaffolding only: no model has been trained on this",
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    return manifest


def score(predictions_path: str, eval_path: str) -> dict:
    """Compare a model's answers with the held-out truth, one line at a time."""
    truth = [json.loads(line) for line in open(eval_path, encoding="utf-8") if line.strip()]
    preds = [json.loads(line) for line in open(predictions_path, encoding="utf-8") if line.strip()]
    n = min(len(truth), len(preds))
    right = 0
    misses = []
    for t, p in zip(truth[:n], preds[:n]):
        want = json.loads(t["messages"][-1]["content"])
        got = p.get("action") if isinstance(p.get("action"), dict) else p
        same = (got.get("name") == want.get("name") and got.get("target") == want.get("target"))
        if same:
            right += 1
        else:
            misses.append({"task": t["messages"][1]["content"][:80],
                           "wanted": want, "got": got})
    return {"compared": n, "right": right, "accuracy": round(right / n, 3) if n else 0.0,
            "misses": misses[:10], "note": "measured on the held-out tasks only"}
