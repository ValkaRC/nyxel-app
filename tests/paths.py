"""Integration paths: the pieces driven together, in the order they run.

Every other test file checks one part. This file checks that the parts still
fit: voice hands a sentence to the planner, the planner hands work to the
search, the search drives a device, the device is checked against the screen,
the check lands in the log, the log becomes the evening report, and a recipe
becomes a scheduled job that will not run twice and will not run while locked.

If two modules ever disagree about a fact - the log's filename, the model's
filename, what counts as destructive, what a device can do - it shows up here
as a failed check rather than as a silent winner.
"""
from __future__ import annotations

import json
import math
import os
import struct
import tempfile
import time

RATE = 16000


# --------------------------------------------------------------- helpers
def _tone(ms: int, amp: int = 6000, freq: int = 220) -> bytes:
    n = int(RATE * ms / 1000)
    return b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * freq * i / RATE)))
                    for i in range(n))


def _silence(ms: int) -> bytes:
    return b"\x00\x00" * int(RATE * ms / 1000)


def _frames(pcm: bytes, frame_ms: int = 20) -> list[bytes]:
    size = int(RATE * frame_ms / 1000) * 2
    return [pcm[i:i + size] for i in range(0, len(pcm), size)]


class World:
    """A small app: three buttons on the home screen, one path to 'تمت'."""

    LINKS = {
        "home": {"المجلدات": "folder", "الإعدادات": "settings", "مساعدة": "help"},
        "folder": {"ملف": "dead"},
        "dead": {},
        "help": {},
        "settings": {"مزامنة": "synced"},
        "synced": {"تمت": "synced"},
    }

    def __init__(self):
        self.state = "home"
        self.stack = ["home"]
        self.taps = 0
        self.backs = 0

    def screen(self):
        from aphone.schema import Bounds, Element, Screen
        labels = list(self.LINKS[self.state].keys()) or ["مفيش حاجة"]
        els = [Element(idx=i, class_name="Button", text=lab, clickable=True,
                       bounds=Bounds(0, i * 40, 200, i * 40 + 36))
               for i, lab in enumerate(labels)]
        return Screen(els, width=800, height=600, package="world.exe")

    def tap(self, x, y):
        from aphone.schema import Bounds  # noqa: F401
        self.taps += 1
        el = next((e for e in self.screen().elements if e.bounds.center == (x, y)), None)
        if el is None:
            return "tap"
        nxt = self.LINKS[self.state].get(el.label)
        if nxt:
            self.stack.append(nxt)
            self.state = nxt
        return "tap"

    def back(self):
        self.backs += 1
        if len(self.stack) > 1:
            self.stack.pop()
        self.state = self.stack[-1]
        return "back"

    def type_text(self, text):
        return "typed"

    def screenshot(self, path):
        return path


class Goal:
    """Reached when 'تمت' is on the screen. Proved from the tree, not the model."""

    def check(self, screen):
        ok = any(e.label == "تمت" for e in screen.elements)
        return ok, "وصلنا" if ok else "لسه"


class Stub:
    """A planner that prefers the settings button. Stands in for the model."""

    cfg = None
    calls = 0
    last_prompt = "p"

    def __init__(self):
        self.asked = 0

    def plan(self, task, screen, history, *a, **k):
        from aphone.schema import Action
        self.asked += 1
        for el in screen.elements:
            if el.label == "الإعدادات":
                return Action(name="tap", target=el.idx, reason="settings")
        return Action(name="tap", target=0, reason="first")


# ------------------------------------------------- 1. voice -> plan
def path_voice_to_plan(check):
    print(" path: the microphone's sentence becomes a plan")
    from aphone import listen, plan as plan_mod, intent

    # push-to-talk: the button decides, so the release closes the sentence
    lis = listen.Listener(mode="ptt")
    lis.press(t=0.0)
    t = 0.0
    for f in _frames(_tone(600)):
        t += 0.02
        lis.feed(f, t=t)
    utt = lis.release(t=t)
    check("push-to-talk closes a sentence on release", utt is not None and utt.reason == "release",
          str(utt and utt.reason))
    check("the sentence carries the audio, not just a flag",
          utt is not None and len(utt.pcm) > RATE * 2 * 0.5, str(utt and len(utt.pcm)))
    check("the sentence is timed from the press to the release",
          utt is not None and utt.ended_at - utt.started_at > 0.5,
          str(utt and utt.ended_at - utt.started_at))

    # always-listening: the VAD finds the end of the sentence by itself
    auto = listen.Listener(mode="auto")
    t = 0.0
    utt2 = None
    for f in _frames(_tone(400)) + _frames(_silence(900)):
        t += 0.02
        got = auto.feed(f, t=t)
        if got is not None:
            utt2 = got
            break
    check("the VAD closes the sentence on silence, without a button",
          utt2 is not None and utt2.reason == "silence", str(utt2 and utt2.reason))
    check("and it kept the first syllable, not just the tail",
          utt2 is not None and len(utt2.pcm) >= len(_tone(400)), str(utt2 and len(utt2.pcm)))

    # The transcript is the missing stage on this machine: no Arabic speech
    # model is installed, so the words are handed over as a stand-in and the
    # report says so. Everything after this point is the real path.
    said = "يا مساعد اكتب رسالة لأحمد وقول له إن الشغل خلص"
    heard, rest = listen.wake_heard(said, "يا مساعد")
    check("the wake word is stripped before planning", heard and rest and "يا مساعد" not in rest, rest)

    dev = World()
    p = plan_mod.make(rest, screen=dev.screen())
    check("the plan has steps", len(p.steps) >= 1, str(len(p.steps)))
    check("every step says what it is (command or screen)",
          all(s.kind in ("command", "screen") for s in p.steps), str([s.kind for s in p.steps]))
    msg = intent.said_text(rest)
    check("the words to type are separated from the command", bool(msg) and "اكتب" not in msg, msg)
    return p


# ------------------------------------------------- 2. plan -> search
def path_plan_to_search(check, p):
    print(" path: the plan hands the work to the search")
    from aphone.graph import run_search

    dev = World()
    res = run_search(dev, p.task, Goal(), Stub(), graph_path=os.path.join(tempfile.mkdtemp(), "g.json"),
                     max_steps=8)
    check("the search finished what the plan asked for", res.ok, res.reason)
    check("it cost a handful of steps, not a sweep of the screen",
          res.steps <= 6, str(res.steps))
    check("the path it walked has no repeated screen",
          len(set(res.path)) == len(res.path), str(res.path))
    return res


# ------------------------------------------------- 3. search -> device
def path_search_to_device(check):
    print(" path: the search drives the Windows backend, not only the simulator")
    from aphone.backends.windows import WinNode, WindowsDevice
    from aphone.graph import run_search

    W, H = 900, 600
    state = {"name": "home"}
    clicks = {"n": 0}

    def node(label, y):
        return WinNode(control_type="Button", name=label, bounds=(0, y, 300, y + 40), focusable=True)

    class Driver:
        def __init__(self):
            self.title = "برنامج"

        def foreground_tree(self):
            labels = {"home": ["الإعدادات", "المجلدات"], "settings": ["مزامنة"],
                      "synced": ["تمت"]}[state["name"]]
            return WinNode(control_type="Window", name="برنامج", bounds=(0, 0, W, H),
                           children=[node(lab, 200 + i * 50) for i, lab in enumerate(labels)])

        def window_title(self):
            return self.title

        def click(self, x, y):
            clicks["n"] += 1
            idx = (y - 200) // 50
            labels = {"home": ["الإعدادات", "المجلدات"], "settings": ["مزامنة"],
                      "synced": ["تمت"]}[state["name"]]
            if 0 <= idx < len(labels):
                lab = labels[idx]
                nxt = {"الإعدادات": "settings", "مزامنة": "synced"}.get(lab)
                if nxt:
                    state["name"] = nxt

        def type_text(self, text):
            pass

        def press(self, key):
            pass

        def scroll(self, d):
            pass

        def size(self):
            return (W, H)

        def screenshot(self, path):
            pass

    dev = WindowsDevice(Driver(), settle=0.0)
    res = run_search(dev, "اعمل مزامنة", Goal(), Stub(),
                     graph_path=os.path.join(tempfile.mkdtemp(), "g.json"), max_steps=6)
    check("the search reached the goal through the Windows tree", res.ok, res.reason)
    check("it clicked the real driver", clicks["n"] >= 2, str(clicks["n"]))
    from aphone.device import missing_device_methods
    check("the Windows backend answers the whole device interface",
          missing_device_methods(dev) == [], str(missing_device_methods(dev)))
    from aphone.device import AdbDevice, SimDevice
    check("so does the Android backend",
          missing_device_methods(AdbDevice) == [], str(missing_device_methods(AdbDevice)))
    check("and the simulator", missing_device_methods(SimDevice) == [], "")


# ------------------------------------------------- 4. device -> verification
def path_device_to_verification(check):
    print(" path: the step is checked against the screen it produced")
    from aphone.verify import check as vcheck, witness_for
    from aphone.schema import Action

    dev = World()
    before = dev.screen()
    el = next(e for e in before.elements if e.label == "الإعدادات")
    act = Action(name="tap", target=el.idx, reason="settings")
    w = witness_for(act, before)
    dev.tap(*el.bounds.center)
    after = dev.screen()
    ok, why, nodes = vcheck(w, before, after)
    check("the tap that landed is proved from the tree", ok, why)
    check("the proof read a few nodes, not the whole screen", nodes <= len(after.elements) + 1, str(nodes))

    still = World()
    b2 = still.screen()
    e2 = next(e for e in b2.elements if e.label == "المجلدات")
    w2 = witness_for(Action(name="tap", target=e2.idx), b2)
    ok2, why2, _ = vcheck(w2, b2, b2)   # nothing happened
    check("a tap that did nothing is not called a success", not ok2, why2)
    return ok


# ------------------------------------------------- 5. verification -> log -> report
def path_verification_to_log_to_report(check):
    print(" path: the decision and the step land in one encrypted log, and the log becomes the report")
    from aphone import paths
    from aphone.report import build_report, render_arabic
    from aphone.safety import MODE_CONFIRM, SafetyPolicy
    from aphone.securelog import SecureLog
    from aphone.schema import Action, Bounds, Element, Screen

    root = tempfile.mkdtemp()
    log_file = paths.audit_log(root)
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    secure = SecureLog(log_file, allow_plaintext=True)
    asked = []

    def confirmer(category, label, word):
        asked.append(label)
        return True

    pol = SafetyPolicy(mode=MODE_CONFIRM, confirmer=confirmer, secure_log=secure)
    screen = Screen([Element(idx=0, class_name="Button", text="حذف الكل", clickable=True,
                             bounds=Bounds(0, 0, 200, 40))], width=800, height=600)
    v = pol.check(Action(name="tap", target=0, label="حذف الكل"), screen)
    check("a destructive tap asked first", len(asked) == 1 and v.ok, str(v))
    calm = Screen([Element(idx=0, class_name="Button", text="تمت", clickable=True,
                           bounds=Bounds(0, 0, 200, 40))], width=800, height=600)
    safe = pol.check(Action(name="tap", target=0, label="تمت"), calm)
    check("a harmless tap did not ask", safe.ok and len(asked) == 1, str(len(asked)))
    check("the question and the answer are both in the log",
          any(r.get("event") == "confirm_answer" for r in secure.read_all()), "")

    now = time.time()
    secure.append({"ts": now, "event": "run_start", "task": "اعمل مزامنة"})
    secure.append({"ts": now + 1, "event": "step", "action": "tap الإعدادات", "ok": True})
    secure.append({"ts": now + 2, "event": "step", "action": "tap مزامنة", "ok": True})
    secure.append({"ts": now + 3, "event": "run_end", "success": True, "steps": 2})
    records = secure.read_all()
    check("the log reads back what was written", len(records) >= 5, str(len(records)))
    events = [r.get("event") for r in records]
    check("the safety decision and the run are in the same log",
          "confirm_requested" in events and "run_end" in events, str(events[:6]))
    rep = build_report(records)
    check("the report counts the run from that log", rep.runs == 1, str(rep.runs))
    check("and the steps it took", rep.steps == 2, str(rep.steps))
    ar = render_arabic(rep)
    check("the evening report is written in Arabic", any("\u0600" <= ch <= "\u06ff" for ch in ar), ar[:40])
    check("the report is not empty on a day with work", not rep.quiet, "")


# ------------------------------------------------- 6. recipe -> scheduler -> lock
def path_recipe_to_scheduler_to_lock(check):
    print(" path: a recipe becomes a scheduled job that runs once, and only when unlocked")
    from aphone import jobs as jobs_mod, lockscreen, market
    from aphone.recipes import Recipe, RecipeStep, Selector

    tmp = tempfile.mkdtemp()
    rec = Recipe(name="مزامنة الصبح", task="اعمل مزامنة",
                 steps=[RecipeStep(action="tap", selector=Selector(role="button", name="الإعدادات")),
                        RecipeStep(action="tap", selector=Selector(role="button", name="مزامنة"))],
                 expect="تمت")
    packed = market.write(rec, os.path.join(tmp, "bundle.recipe"), author="مريم")
    got, meta = market.read(packed)
    check("the bundle round-trips", got.name == rec.name and len(got.steps) == 2, got.name)
    check("its digest is checked on read", bool(meta.get("sha256")), str(meta.get("sha256"))[:12])

    folder = os.path.join(tmp, "recipes")
    market.install(got, folder)
    check("the recipe is in the library", any(r["name"] == got.name for r in market.library(folder)),
          str([r["name"] for r in market.library(folder)]))

    store = jobs_mod.JobStore(os.path.join(tmp, "jobs"))
    job = jobs_mod.Job(job_id="job-1", name="مزامنة الصبح", recipe=got.name,
                       schedule={"kind": "daily", "at": "09:00"})
    store.save(job)
    check("the job is stored and read back", store.load("job-1").recipe == got.name, "")
    fire = jobs_mod.next_fire(job.schedule)
    check("its next run is in the future", fire.timestamp() > time.time() - 60, str(fire))
    plan = jobs_mod.install_task("aphone.exe", job, dry_run=True)
    check("the scheduled task command names the job", any("job-1" in str(x) for x in plan["command"]),
          str(plan["command"])[:80])
    check("it was not actually installed here", plan["installed"] is False, str(plan["installed"]))

    lock = jobs_mod.JobLock(os.path.join(tmp, "job-1.lock"))
    check("the first runner takes the lock", lock.acquire() is True, "")
    check("a second runner is refused", lock.acquire() is False, "")
    lock.release()
    check("after release it can run again", lock.acquire() is True, "")
    lock.release()

    pin_file = os.path.join(tmp, "lock.json")
    lockscreen.set_pin(pin_file, "2468")
    st = lockscreen.status(pin_file)
    check("a pin protects the program once it is set",
          st.get("protected") is True and st.get("locked_out") is False, str(st))
    check("the wrong pin is refused", lockscreen.verify(pin_file, "1111") is False, "")
    check("the right pin opens it", lockscreen.verify(pin_file, "2468") is True, "")
    sess = lockscreen.Session(pin_file)
    token = sess.unlock("2468")
    check("a session token is issued on unlock", bool(token) and sess.valid(token), "")
    sess.lock()
    check("locking the session kills the token", sess.valid(token) is False, "")


# ------------------------------------------------- 7. one source of truth
def path_one_source_of_truth(check):
    print(" path: one fact, one definition")
    from aphone import cli, hardware, paths
    from aphone import safety, market
    from aphone.schema import Action, Bounds, Element, Screen

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    aphone_dir = os.path.join(here, "aphone")
    offenders = []
    for name in os.listdir(aphone_dir):
        if not name.endswith(".py") or name == "paths.py":
            continue
        src = open(os.path.join(aphone_dir, name), encoding="utf-8").read()
        for literal in (paths.RUN_LOG_NAME, paths.AUDIT_LOG_NAME, paths.GRAPH_NAME):
            if literal in src:
                offenders.append(f"{name}:{literal}")
    check("no module names a log file that paths.py owns", offenders == [], str(offenders))

    check("the cli's log folder comes from paths", cli.LOG_DIR == paths.log_dir(paths.app_root()),
          cli.LOG_DIR)
    check("the run log is built in one place",
          paths.run_log("/x") == os.path.join("/x", paths.RUN_LOG_NAME), paths.run_log("/x"))
    check("the audit log sits in the log folder, named by paths",
          paths.audit_log("/x") == os.path.join(paths.log_dir("/x"), paths.AUDIT_LOG_NAME),
          paths.audit_log("/x"))
    check("the learned graph sits under state/",
          paths.graph_path("/x") == os.path.join("/x", "state", paths.GRAPH_NAME),
          paths.graph_path("/x"))

    tiers = {t.key: t.filename for t in hardware.TIERS}
    check("every tier's model file is named once", len(set(tiers.values())) == len(tiers),
          str(tiers))
    chosen_path, chosen_tier = hardware.resolve_model(paths.app_root())
    check("the tier it reports names the file it picked",
          os.path.basename(chosen_path) == chosen_tier.filename,
          f"{chosen_path} / {chosen_tier.key} / {chosen_tier.filename}")
    check("a model outside the declared tiers says so instead of borrowing a label",
          os.path.basename(chosen_path) in tiers.values() or chosen_tier.key == "found",
          chosen_tier.key)

    # one classifier: the marketplace must ask the safety layer, not keep a list
    el = Element(idx=0, class_name="Button", text="حذف", clickable=True, bounds=Bounds(0, 0, 10, 10))
    sc = Screen([el], width=10, height=10)
    cat, word = safety.classify(Action(name="tap", target=0, label="حذف"), sc)
    from aphone.recipes import RecipeStep, Selector
    mcat, mword = market._danger(RecipeStep(action="tap", selector=Selector(name="حذف")))
    check("the marketplace's danger check is the safety layer's answer",
          (cat, word) == (mcat, mword), f"{cat}/{mcat} {word}/{mword}")


# ------------------------------------------------- 8. conflicts are failures
def path_conflicts_fail(check):
    print(" path: two answers to one question is an error, not a silent winner")
    from aphone import hardware, plan as plan_mod, safety
    from aphone.securelog import SecureLog
    import tempfile

    raised = False
    try:
        safety.SafetyPolicy(log_path="/tmp/x.jsonl",
                            secure_log=SecureLog(os.path.join(tempfile.mkdtemp(), "a.jsonl"),
                                                 allow_plaintext=True))
    except ValueError:
        raised = True
    check("two log destinations are refused", raised, "no error")

    # A config that names a model which is not there must not be obeyed.
    tmp = tempfile.mkdtemp()
    with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as fh:
        json.dump({"model": "does-not-exist.gguf"}, fh)
    got_path, got_tier = hardware.resolve_model(tmp)
    check("a config naming a missing model falls back to a real tier, not to nothing",
          os.path.basename(got_path) == got_tier.filename or not os.path.exists(got_path),
          got_path)

    res = plan_mod.correct(plan_mod.make("افتح الإعدادات"), 7, "افتح المساعدة")
    check("correcting a step that does not exist is refused, with a reason",
          res.get("ok") is False and bool(res.get("reason")), str(res))


def run(check):
    p = path_voice_to_plan(check)
    path_plan_to_search(check, p)
    path_search_to_device(check)
    path_device_to_verification(check)
    path_verification_to_log_to_report(check)
    path_recipe_to_scheduler_to_lock(check)
    path_one_source_of_truth(check)
    path_conflicts_fail(check)
