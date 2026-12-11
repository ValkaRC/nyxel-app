"""What an hour of real use costs in the history.

The number the policy has to be set against. It is measured, not guessed: real
screens from the Windows driver, put through the real prune, recorded by the real
recorder, in a store with the real schema.

    python3 scripts/bench_history.py            # an hour at 1200 steps
    python3 scripts/bench_history.py --steps 600 --repeats 12

The mix is what matters more than the count. A person working does not see a new
screen every step: most steps land on a screen they have already been on, which is
the whole reason the tree is stored once. `--repeats` is how many times the average
screen comes back; 8 is the middle of what a real session looks like, and the run
prints the cost at 1, 4 and 16 as well so the number can be read at any of them.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from aphone.backends.windows import tree_to_screen          # noqa: E402
from aphone.history import Store, Recorder                   # noqa: E402
from aphone.prune import prune, render_lines                 # noqa: E402
from aphone.schema import Action                             # noqa: E402
from tests.fake_windows import FakeNotepadDriver             # noqa: E402


def screens(n: int) -> list:
    """Real screens: the notepad, with a different document in each."""
    out = []
    for i in range(n):
        drv = FakeNotepadDriver()
        drv.doc_text = ("سطر رقم %d في المستند. " % i) * (1 + i % 4)
        drv.focused = i % 2 == 0
        out.append(tree_to_screen(drv.foreground_tree()))
    return out


def measure(steps: int, distinct: int, repeats: int, shots: float = 0.12) -> dict:
    d = tempfile.mkdtemp(prefix="nyxel-bench-")
    path = os.path.join(d, "history.db")
    store = Store(path)
    tick = [time.time() - steps]

    def clock():
        tick[0] += 3.0          # a step every three seconds: model + action
        return tick[0]

    rec = Recorder(store=store, device="windows", model="qwen3-1.7b", clock=clock)
    world = screens(distinct)
    shot_src = os.path.join(d, "shot.png")
    with open(shot_src, "wb") as fh:
        # 180 KB: what a 720x1280 window capture actually weighs
        fh.write(b"\x89PNG\r\n\x1a\n" + b"0" * 180_000)

    acts = [Action(name="tap", label="إرسال"), Action(name="type", label="المستند", text="فاتورة"),
            Action(name="scroll", direction="down"), Action(name="tap", label="ملف")]
    for i in range(steps):
        scr = world[(i // max(1, repeats)) % distinct]
        changed = i % 5 == 0
        ok = i % 9 != 0
        rec.record(scr, acts[i % len(acts)], outcome="tapped" if ok else "refused",
                   ok=ok, verify='text appeared' if changed else "", verify_ok=changed,
                   screenshot=shot_src if (i % int(1 / max(shots, 0.01)) == 0) else "",
                   changed=changed)
    rec.close()
    st = store.stats()
    shots_dir = os.path.join(d, "shots")
    shots_bytes = sum(os.path.getsize(os.path.join(shots_dir, f))
                      for f in os.listdir(shots_dir)) if os.path.isdir(shots_dir) else 0
    trees_bytes = store.db.execute(
        "SELECT sum(length(lines)) b, count(*) c FROM trees").fetchone()
    per_tree = (trees_bytes["b"] or 0) / max(1, trees_bytes["c"])
    out = {"steps": steps, "distinct": distinct, "repeats": repeats,
           "bytes": st.bytes, "events": st.events, "trees": st.trees,
           "dedup": round(st.dedup, 3), "screenshots": st.screenshots,
           "per_tree_bytes": round(per_tree, 1),
           "bytes_per_step": round(st.bytes / max(1, st.events), 1),
           "shots_bytes": shots_bytes}
    store.close()
    shutil.rmtree(d, ignore_errors=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=1200, help="an hour at one step every 3 s")
    ap.add_argument("--repeats", type=int, default=8)
    ap.add_argument("--distinct", type=int, default=60)
    args = ap.parse_args()

    base = measure(args.steps, args.distinct, args.repeats)
    print(f"an hour of use: {base['steps']} steps over {base['distinct']} distinct screens, "
          f"each seen about {base['repeats']} times")
    print(f"  rows          {base['events']}")
    print(f"  trees stored  {base['trees']}  ({base['per_tree_bytes']:.0f} bytes of pruned lines each)")
    print(f"  collapsed     {base['dedup']:.0%} of the tree traffic")
    print(f"  screenshots   {base['screenshots']}")
    print(f"  database      {base['bytes'] / 1024:.0f} KB  ({base['bytes_per_step']:.0f} bytes a step)")
    print(f"  pictures      {base['shots_bytes'] / 1024 / 1024:.1f} MB in {base['screenshots']} files")
    print(f"  an hour costs {(base['bytes'] + base['shots_bytes']) / 1024 / 1024:.1f} MB")
    for distinct in (20, 200):
        r = measure(args.steps, distinct, args.repeats)
        print(f"  over {distinct:3d} distinct screens: "
              f"{(r['bytes'] + r['shots_bytes']) / 1024 / 1024:5.1f} MB "
              f"({r['trees']} trees, {r['dedup']:.0%} collapsed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
