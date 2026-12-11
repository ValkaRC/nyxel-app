"""A real run, recorded, then asked about. The proof that the history works.

Not a test: the tests are in tests/run_tests.py. This runs the actual agent loop
against the Windows driver, with a scripted planner standing in for the model so it
needs no model and no network, and then asks the store two questions the way a
person would.

    python3 scripts/demo_history.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from aphone.agent import Agent                                  # noqa: E402
from aphone.backends.windows import WindowsDevice               # noqa: E402
from aphone.goals import ContainsTextGoal                       # noqa: E402
from aphone.history import Recorder, Store, answer              # noqa: E402
from aphone.schema import Action                                # noqa: E402
from tests.fake_windows import FakeNotepadDriver                # noqa: E402

NOTE = "الفاتورة رقم ٤٢ جاهزة"


class ScriptedPlanner:
    """Stands in for the model: the point here is the recording, not the judgement."""

    def __init__(self):
        self.calls = 0

    def plan(self, task, screen, history, note="", scene="", message="", contact="",
             finished=False):
        self.calls += 1
        if self.calls == 1:
            doc = [e for e in screen.elements if e.editable][0]
            return Action(name="tap", target=doc.idx, reason="focus the document",
                          label=f"tap [{doc.idx}] document")
        if self.calls == 2:
            return Action(name="type", text=message, reason="type the note",
                          label="type the MESSAGE")
        return Action(name="done", reason="the note is written", label="done")


def main() -> int:
    d = tempfile.mkdtemp(prefix="nyxel-demo-")
    db = os.path.join(d, "history.db")
    drv = FakeNotepadDriver()
    dev = WindowsDevice(drv)
    rec = Recorder(store=Store(db), device="windows", model="scripted")
    agent = Agent(ScriptedPlanner(), dev, "اكتب الفاتورة في المفكرة", os.path.join(d, "run"),
                  message=NOTE, goal=ContainsTextGoal(text=NOTE), recorder=rec, verbose=False)
    result = agent.run()
    rec.close()
    print(f"the run: {result.reason}  ({len(result.steps)} steps, {result.seconds:.2f} s)")

    store = Store(db)
    st = store.stats()
    print(f"recorded: {st.events} rows, {st.trees} trees, {st.bytes} bytes")
    for row in store.events(limit=10, order="ASC"):
        print(f"  row {row['id']}  {row['action'] or '-':6s} {row['target'] or row['arg']!r:28s} "
              f"ok={row['ok']} changed={row['changed']} tree={row['tree_hash']}")

    for question in ("امتى كتبت الفاتورة", "what did I do today"):
        print()
        print(answer(store, question, limit=5).render(limit=5))
    store.close()
    print()
    print(f"(the store was {db}; deleting it with the demo)")
    shutil.rmtree(d, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
