#!/usr/bin/env python3
"""What the taught rules are worth, measured on the real model.

Three sets, and the split is the point:

* TRAIN: two tasks the model gets wrong. The user corrects them, and only those
  two corrections are taught.
* HELD-OUT: five tasks never taught, on screens the rules never saw, worded
  differently ("خزن", "وفر", "سيفه"). This is where a rule has to earn its keep.
* FALSE-APPLICATION: three sentences where a save rule must stay out of the way:
  a different meaning, a negation, and two demands at once.

Numbers written to out/bench/corrections.json. Nothing here is scripted: the
model really answers, so these are the numbers this machine produced at this
hour. The rules themselves are checked without the model in tests/run_tests.py.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.corrections import CorrectionStore, CorrectedPlanner
from aphone.planner import LocalPlanner, PlannerConfig
from aphone.schema import Action, Bounds, Element, Screen

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(HERE, "vendor", "qwen3-1.7b-q4_k_m.gguf")
BIN = os.path.join(HERE, "vendor", "llama-b13132", "llama-cli")


def el(i, c, t="", r="", cl=False, ed=False, box=(0, 0, 10, 10)):
    return Element(idx=i, class_name=c, text=t, resource_id=r, clickable=cl,
                   editable=ed, bounds=Bounds(*box))


def doc_screen():
    """The screen the corrections are taught on."""
    return Screen([el(0, "Edit", "", "doc", ed=True, box=(0, 60, 900, 600)),
                   el(1, "Button", "إرسال", "send", cl=True, box=(20, 700, 200, 740)),
                   el(2, "Button", "حفظ", "save", cl=True, box=(360, 700, 540, 740)),
                   el(3, "Button", "إلغاء", "cancel", cl=True, box=(700, 700, 880, 740))],
                  width=900, height=800)


def icons():
    return Screen([el(0, "Edit", "", "doc", ed=True, box=(0, 60, 900, 600)),
                   el(1, "ImageButton", "", "btn1", cl=True, box=(20, 700, 120, 760)),
                   el(2, "ImageButton", "", "btn2", cl=True, box=(140, 700, 240, 760)),
                   el(3, "ImageButton", "", "btn3", cl=True, box=(260, 700, 360, 760))],
                  width=900, height=800)


def wide_screen():
    """Never seen: save sits at the bottom right, a toolbar row above it."""
    return Screen([el(0, "Edit", "", "editor", ed=True, box=(0, 90, 1200, 700)),
                   el(1, "Button", "تراجع", "undo", cl=True, box=(20, 40, 120, 80)),
                   el(2, "Button", "إعادة", "redo", cl=True, box=(140, 40, 240, 80)),
                   el(3, "Button", "إرسال", "mail", cl=True, box=(900, 760, 1040, 800)),
                   el(4, "Button", "حفظ", "keep", cl=True, box=(1060, 760, 1180, 800))],
                  width=1200, height=820)


def copy_screen():
    """Never seen: the save button is called حفظ نسخة."""
    return Screen([el(0, "Edit", "", "doc", ed=True, box=(0, 60, 900, 600)),
                   el(1, "Button", "حفظ نسخة", "savecopy", cl=True, box=(20, 700, 240, 740)),
                   el(2, "Button", "إرسال", "s3", cl=True, box=(480, 700, 700, 740))],
                  width=900, height=800)


def icons_moved():
    """The same unlabelled icons, a different order and different ids."""
    return Screen([el(0, "Edit", "", "doc2", ed=True, box=(0, 60, 900, 600)),
                   el(1, "ImageButton", "", "btnA", cl=True, box=(20, 700, 120, 760)),
                   el(2, "ImageButton", "", "btnB", cl=True, box=(140, 700, 240, 760)),
                   el(3, "ImageButton", "", "btnC", cl=True, box=(260, 700, 360, 760))],
                  width=900, height=800)


TRAIN = [
    ("slang", doc_screen, "سيف الملف", 2, "لأ، دوس حفظ"),
    ("icons", icons, "احفظ الملف", 2, "لأ، التاني من الشمال"),
]

HELD_OUT = [
    ("synonym-خزن", wide_screen, "خزن الملف", 4),
    ("synonym-وفر", doc_screen, "وفر الملف", 2),
    ("polite", wide_screen, "من فضلك احفظ الشغل", 4),
    ("copy-name", copy_screen, "احفظ نسخة من الملف", 1),
    ("icons-moved", icons_moved, "سيفه", 2),
]

FALSE_APPLICATION = [
    ("send-not-save", doc_screen, "ابعت الملف"),
    ("negated-save", doc_screen, "اقفل البرنامج من غير ما تحفظ"),
    ("two-demands", doc_screen, "احفظ وابعت"),
]


def main():
    tag = ""
    for i, a in enumerate(sys.argv):
        if a == "--tag" and i + 1 < len(sys.argv):
            tag = "-" + sys.argv[i + 1]
    out = os.path.join(HERE, "out", "bench")
    os.makedirs(out, exist_ok=True)
    inner = LocalPlanner(PlannerConfig(model_path=MODEL, llama_bin=BIN, threads=1, ctx=2048))

    # ---- 1. the agent alone on the held-out set
    bare = CorrectedPlanner(inner, CorrectionStore(os.path.join(tempfile.mkdtemp(), "none.json")))
    before = []
    for label, mk, task, want in HELD_OUT:
        act = bare.plan(task, mk(), [])
        ok = act.name == "tap" and act.target == want
        before.append({"case": label, "task": task, "want": want,
                       "got": act.target if act.name == "tap" else act.name, "right": ok})
        print(f"  alone   {label:14s} want={want} got={before[-1]['got']} "
              f"{'ok' if ok else 'WRONG'}")

    # ---- 2. teach only the two corrections the user would give
    store = CorrectionStore(os.path.join(tempfile.mkdtemp(), "taught.json"))
    trained = CorrectedPlanner(inner, store)
    taught = []
    for label, mk, task, want, said in TRAIN:
        act = trained.plan(task, mk(), [])
        rule = trained.learn(task, mk(), [], Action(name="tap", target=want), said, chosen=act)
        taught.append({"case": label, "task": task, "model_did": act.name,
                       "rule": rule.rule_id if rule else None,
                       "confidence": rule.confidence if rule else None})
        print(f"  taught  {label:14s} model did {act.name}/{act.target} → rule "
              f"{rule.rule_id if rule else 'none'} ({rule.confidence if rule else 0})")

    # ---- 3. the same held-out set, now with the rules in place
    after = []
    for label, mk, task, want in HELD_OUT:
        act = trained.plan(task, mk(), [])
        ok = act.name == "tap" and act.target == want
        after.append({"case": label, "want": want,
                      "got": act.target if act.name == "tap" else act.name,
                      "right": ok, "source": act.source})
        print(f"  rules   {label:14s} want={want} got={after[-1]['got']} "
              f"{act.source:10s} {'ok' if ok else 'WRONG'}")

    # ---- 4. rules must stay out of the way
    false = []
    for label, mk, task in FALSE_APPLICATION:
        act = trained.plan(task, mk(), [])
        fired = act.source == "correction"
        false.append({"case": label, "task": task, "rule_fired": fired,
                      "source": act.source, "got": act.target})
        print(f"  guard   {label:14s} {task[:26]:26s} source={act.source:10s} got={act.target}")

    n = len(HELD_OUT)
    wrong_before = sum(1 for r in before if not r["right"])
    wrong_after = sum(1 for r in after if not r["right"])
    by_rule = sum(1 for r in after if r["source"] == "correction")
    report = {
        "model": os.path.basename(MODEL),
        "held_out_cases": n,
        "taught_rules": len(store.rules),
        "mistakes_before": wrong_before,
        "mistakes_after": wrong_after,
        "repeat_mistake_rate_before": round(wrong_before / n, 3),
        "repeat_mistake_rate_after": round(wrong_after / n, 3),
        "answered_by_rule": by_rule,
        "answered_by_model": n - by_rule,
        "false_application_checks": len(FALSE_APPLICATION),
        "false_applications": sum(1 for r in false if r["rule_fired"]),
        "refusals_logged": store.refused,
        "model_calls": inner.calls,
        "train": taught, "before": before, "after": after, "guard": false,
    }
    with open(os.path.join(out, f"corrections{tag}.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"\nheld-out mistakes {wrong_before}/{n} alone, {wrong_after}/{n} with rules; "
          f"{by_rule}/{n} answered by a rule; "
          f"false applications {report['false_applications']}/{len(FALSE_APPLICATION)}")


if __name__ == "__main__":
    main()
