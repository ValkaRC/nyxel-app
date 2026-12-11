"""A demonstration of the frozen build, step by step, with the evidence beside each step.

The point is range, not a trick: launch a program, read its tree, type Arabic into it, save it
through the program's own dialog, and prove the result by reading the file on disk. Every step
carries its screenshot, the control it found, what it typed and what it read back. A step that
fails is recorded as failed - the page shows it rather than closing the gap.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import subprocess
import time

TEXT = "مرحبا من الوكيل العربي. ده اختبار الكتابة على ويندوز."

CAPTIONS = {
    1: "شغّلت المفكرة",
    2: "قريت الشاشة ولقيت الخانة اللي بتاخد كلام",
    3: "كتبت جملة بالعربي وقرأتها تاني",
    4: "الحفظ من نافذة الحفظ",
    5: "الملف على القرص",
}


def step(n: int, ok: bool | None, evidence: list[str], image: str = "") -> dict:
    return {"n": n, "caption": CAPTIONS[n], "ok": ok, "evidence": list(evidence), "image": image}


def page(steps: list[dict], out_dir: str, title: str = "نيكسل — تجربة على ويندوز") -> str:
    """One file he can scroll: the caption, the picture, and the evidence for each step."""
    rows = []
    for s in steps:
        mark = {True: "تمام", False: "فشلت", None: "مش متأكد"}[s["ok"]]
        colour = {True: "#1b5e20", False: "#b71c1c", None: "#6d4c41"}[s["ok"]]
        img = ""
        path = os.path.join(out_dir, s["image"]) if s["image"] else ""
        if path and os.path.exists(path):
            with open(path, "rb") as fh:
                img = ("<img src='data:image/png;base64,"
                       + base64.b64encode(fh.read()).decode() + "'>")
        ev = "".join(f"<li>{html.escape(e)}</li>" for e in s["evidence"])
        rows.append(
            f"<section><h2><span style='color:{colour}'>[{mark}]</span> {s['n']}. "
            f"{html.escape(s['caption'])}</h2>{img}<ul>{ev}</ul></section>")
    body = "\n".join(rows)
    doc = f"""<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
 body{{font-family:"Segoe UI","Tahoma",sans-serif;background:#fafafa;color:#222;
       max-width:1000px;margin:0 auto;padding:24px;line-height:1.7}}
 h1{{font-size:26px}} h2{{font-size:20px;margin-bottom:8px}}
 section{{background:#fff;border:1px solid #e0e0e0;border-radius:10px;padding:18px;
          margin:18px 0;box-shadow:0 1px 3px rgba(0,0,0,.06)}}
 img{{max-width:100%;border:1px solid #ccc;border-radius:6px;margin:10px 0}}
 ul{{margin:6px 18px 0 0;padding:0}} li{{margin:2px 0;font-family:monospace;direction:ltr;
       text-align:left;background:#f5f5f5;padding:4px 8px;border-radius:4px}}
 p.note{{color:#555}}
</style>
<h1>{html.escape(title)}</h1>
<p class="note">كل خطوة معاها صورة الشاشة والدليل: العنصر اللي لقاه، اللي كتبه، واللي قراه تاني.</p>
{body}
</html>"""
    out = os.path.join(out_dir, "demo.html")
    os.makedirs(out_dir, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(doc)
    return out


def _digest(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _picture(drv, out_dir: str, name: str, previous: str) -> tuple[str, str, str]:
    """(file name or "", digest, note).

    Two steps that look identical on screen are not two pieces of evidence. A frame that is
    byte for byte the one before it is dropped and said out loud, because a page where step 5
    shows step 4's picture is a claim with nothing behind it.
    """
    path = os.path.join(out_dir, name)
    try:
        drv.screenshot(path)
    except Exception:
        return "", previous, "مقدرتش أصور الشاشة"
    digest = _digest(path)
    if previous and digest == previous:
        try:
            os.remove(path)
        except OSError:
            pass
        return "", digest, "الشاشة ما اتغيرتش عن الخطوة اللي قبلها، فمفيش صورة جديدة"
    return name, digest, ""


def _save(steps, out_dir):
    with open(os.path.join(out_dir, "steps.json"), "w", encoding="utf-8") as fh:
        json.dump({"steps": steps}, fh, ensure_ascii=False, indent=2)
    return page(steps, out_dir)


def run(out_dir: str, drv=None, dev=None, save_as=None, launch=None) -> int:
    """Drive the desktop. Every failure is a recorded step, never a quiet exit.

    The driver, the device and the save are injectable so the whole chain - including the
    parts that talk to a real window - runs against the double in the test suite. A demo that
    is only ever exercised on a Windows runner is a demo nobody has read the code of.
    """
    from . import apps

    os.makedirs(out_dir, exist_ok=True)
    steps: list[dict] = []
    # the resolve happens before the driver is imported: a machine that cannot open a
    # program still gets a page that says why, instead of an import error
    res = apps.resolve("افتح المفكرة")
    if not res.by_command:
        steps.append(step(1, False, ["مقدرتش ألاقي أمر مباشر لفتح المفكرة", f"السبب: {res.why}"]))
        print(_save(steps, out_dir))
        return 1

    if drv is None:
        from .backends.windows import PywinautoDriver, WindowsDevice

        drv = PywinautoDriver()
        dev = WindowsDevice(drv, settle=0.4)
    elif dev is None:
        from .backends.windows import WindowsDevice

        dev = WindowsDevice(drv, settle=0.0)
    launched = (launch or apps.run)(res.command)
    time.sleep(3.0)
    title = drv.window_title()
    shot, last, note = _picture(drv, out_dir, "01_launch.png", "")
    steps.append(step(1, bool(launched.get("ok")) and "Notepad" in title,
                      [f"program: {res.command.program}",
                       f"launched pid: {launched.get('launched')}",
                       f"foreground title: {title!r}"] + ([note] if note else []), shot))
    if "Notepad" not in title:
        print(_save(steps, out_dir))
        return 1

    tree = drv.foreground_tree()
    editable = [n for n in _walk(tree) if (n.control_type or "") in ("Document", "Edit")]
    shot, last, note = _picture(drv, out_dir, "02_tree.png", last)
    steps.append(step(2, bool(editable),
                      [f"nodes in the tree: {_count(tree)}",
                       "text controls found by role: "
                       + str([(n.control_type, n.name, getattr(n, "idx", None))
                              for n in editable][:3])] + ([note] if note else []), shot))
    if not editable:
        print(_save(steps, out_dir))
        return 1

    ctrl = editable[0]
    x, y = _center(ctrl.bounds, drv)
    dev.tap(x, y)
    typed = dev.type_text(TEXT)
    time.sleep(0.8)
    # the device has no read of its own; the driver does, and it is the one that can say
    # "I cannot see this field" instead of "the text did not land"
    readback = drv.focused_value()
    shot, last, note = _picture(drv, out_dir, "03_typed.png", last)
    landed = dev.last_typing.get("landed")
    steps.append(step(3, landed,
                      [f"typed: {TEXT}",
                       f"how it landed: {dev.last_typing.get('path') or 'nothing'} "
                       f"(tried: {dev.last_typing.get('tried')})",
                       f"read back: {readback[:80]!r}",
                       f"contains the sentence: {TEXT in readback}"]
                      + ([note] if note else []), shot))

    endpoint = os.path.join(out_dir, "نص-التجربة.txt")
    saved, why = (save_as or _save_as)(drv, endpoint)
    shot, last, note = _picture(drv, out_dir, "04_saved.png", last)
    steps.append(step(4, saved, why + ([note] if note else []), shot))

    on_disk = os.path.exists(endpoint)
    detail = [f"path: {endpoint}", f"exists: {on_disk}"]
    if on_disk:
        raw = open(endpoint, "rb").read()
        detail.append(f"bytes: {len(raw)} sha256: {hashlib.sha256(raw).hexdigest()[:16]}")
        found = False
        for enc in ("utf-8-sig", "utf-8", "utf-16"):
            try:
                found = TEXT in raw.decode(enc)
                detail.append(f"decoded as {enc}: contains the Arabic: {found}")
                break
            except Exception:
                continue
    else:
        found = False
    shot, last, note = _picture(drv, out_dir, "05_disk.png", last)
    steps.append(step(5, on_disk and found, detail + ([note] if note else []), shot))

    print(_save(steps, out_dir))
    return 0 if all(s["ok"] for s in steps) else 1


def _walk(node):
    yield node
    for c in (getattr(node, "children", []) or []):
        yield from _walk(c)


def _center(bounds, drv=None):
    """The middle of a control, from (left, top, right, bottom) as the Windows tree reports it."""
    try:
        left, top, right, bottom = [int(v) for v in bounds]
    except Exception:
        left = top = right = bottom = 0
    if right <= left or bottom <= top:
        # a control that reports no rectangle: use the middle of the window rather than (0, 0)
        try:
            w, h = drv.size()
            return w // 2, h // 2
        except Exception:
            return 0, 0
    return (left + right) // 2, (top + bottom) // 2


def _count(node):
    return 1 + sum(_count(c) for c in (getattr(node, "children", []) or []))


def _dialog_windows() -> list[tuple[int, str]]:
    """Top-level dialog windows as (handle, title), seen through the win32 backend.

    The common file dialog is class #32770 and is owned by the program that opened it. Listing
    only the UIA top-level windows missed it: the run of 48552477179 photographed the dialog
    open on screen while the search reported none, because an owned dialog is not handed back
    that way.
    """
    from pywinauto import Desktop

    out: list[tuple[int, str]] = []
    for w in Desktop(backend="win32").windows():
        try:
            cls = w.class_name() or ""
            title = w.window_text() or ""
            handle = w.handle
        except Exception:
            continue
        if cls == "#32770" or "save" in title.lower():
            out.append((int(handle), title))
    return out


def _find_save_dialog(timeout: float = 20.0, enum=None, sleep=None):
    """(handle, title) of the save dialog, or (0, "") if it never appears."""
    enum = enum or _dialog_windows
    sleep = sleep or time.sleep
    end = time.time() + timeout
    while time.time() < end:
        for handle, title in enum():
            if "save" in (title or "").lower():
                return handle, title
        sleep(0.5)
    return 0, ""


# the file list's column headers are Edits too, and one of them is called "Name":
# typing into it is what made the runner put up "A file name can't contain any of
# the following characters" with .txt left in the real box
_LIST_HEADERS = {"name", "date modified", "type", "size", "date created", "search box"}


def _save_target(endpoint: str) -> str:
    """The path the dialog is given: absolute, because a relative one is refused."""
    return os.path.abspath(endpoint)


def _filename_edit(edits):
    """The File name box, by automation id or by its label, never a column header."""
    def name_of(e):
        return (getattr(getattr(e, "element_info", None), "name", "") or "").strip().lower()

    def id_of(e):
        return (getattr(getattr(e, "element_info", None), "automation_id", "") or "").strip()

    for e in edits:
        if id_of(e) == "1001":
            return e
    for e in edits:
        n = name_of(e)
        if "file name" in n or "اسم الملف" in n:
            return e
    rest = [e for e in edits if name_of(e) not in _LIST_HEADERS]
    if rest:
        return rest[-1]
    return edits[0] if edits else None


def _error_dialog(others):
    """The modal box Windows puts up when it refuses a name, if it is there."""
    for w in others:
        try:
            title = (w.window_text() or "").strip()
            texts = " ".join((t.window_text() or "") for t in w.descendants(control_type="Text"))
        except Exception:
            continue
        if "Rename" in title or "can't contain" in texts or "لا يمكن" in texts:
            return w
    return None


def _put_path(target, endpoint: str, ev: list) -> None:
    """Put the path in the dialog's name box, by whichever of its own mechanisms works.

    `set_edit_text` raises COMError on the modern common dialog (seen on the runner:
    -2146233083), and one mechanism failing is not the dialog refusing the path.
    """
    tries = (("set_edit_text", lambda: target.set_edit_text(endpoint)),
             ("set_text", lambda: target.set_text(endpoint)),
             ("type_keys", lambda: (target.click_input(),
                                    target.type_keys(endpoint, with_spaces=True))))
    last = None
    for name, call in tries:
        try:
            call()
        except Exception as exc:
            ev.append(f"{name} failed: {type(exc).__name__}: {exc}")
            last = exc
            continue
        ev.append(f"path entered with {name}")
        return
    raise last if last is not None else RuntimeError("no way to enter the path")


def _ctrl_s():
    from pywinauto.keyboard import send_keys
    send_keys("^s", pause=0.05)


def _dialog_by_handle(handle):
    from pywinauto import Desktop
    return Desktop(backend="uia").window(handle=handle)


def _save_as(drv, endpoint: str, find=None, open_dialog=None, keys=None):
    """Save through the dialog's own controls, by role. Returns (ok, evidence)."""
    ev = []
    (keys or _ctrl_s)()
    handle, title = (find or _find_save_dialog)()
    if not handle:
        return False, ev + ["no save dialog appeared within 20 seconds"]
    ev.append(f"save dialog: {title!r} class #32770")
    opener = open_dialog or _dialog_by_handle
    try:
        dlg = opener(handle)
        typer = enter = None
        if drv is not None:
            def typer(p, _d=drv):
                _d.type_value(p)

            def enter():
                from pywinauto.keyboard import send_keys
                send_keys("{ENTER}", pause=0.01)
        return _fill_and_save(dlg, endpoint, ev, typer=typer, enter=enter)
    except Exception as exc:
        # a dialog that will not be driven is a failed step, never a crash: the run of
        # 48555542398 died on a COMError here and left no page behind at all
        return False, ev + [f"the save dialog would not take the path: "
                            f"{type(exc).__name__}: {exc}"]


def _other_dialogs():
    """Every top-level window, so a format confirmation can be answered."""
    from pywinauto import Desktop
    return list(Desktop(backend="uia").windows())


def _fill_and_save(dlg, endpoint: str, ev: list, others=None, typer=None, enter=None):
    """Drive the dialog's own controls, by role. Returns (ok, evidence).

    When the dialog exposes no Edit at all (the runner's image changed under us once),
    and only then, the path goes into the field that has the focus, and the file on
    disk is the judge. The evidence says which path ran.
    """
    edits = dlg.descendants(control_type="Edit")
    ev.append(f"edits by role: {[(e.element_info.name or '') for e in edits]}")
    if not edits:
        if typer is None or enter is None:
            return False, ev + ["the save dialog has no Edit by role"]
        path = _save_target(endpoint)
        ev.append("no Edit by role: typing the path into the focused field")
        try:
            typer(path)
            time.sleep(0.4)
            enter()
        except Exception as exc:
            return False, ev + [f"the focused field would not take the path: "
                                f"{type(exc).__name__}: {exc}"]
        time.sleep(2.0)
        found = os.path.isfile(endpoint) and os.path.getsize(endpoint) > 0
        ev.append(f"file on disk after the focused-field save: {found}")
        return found, ev
    target = _filename_edit(edits)
    if target is None:
        return False, ev + ["the save dialog has no Edit to type into"]
    ev.append(f"typing the path into: {(target.element_info.name or '')!r} "
              f"id {(getattr(target.element_info, 'automation_id', '') or '')!r}")
    path = _save_target(endpoint)
    ev.append(f"absolute path: {path}")
    _put_path(target, path, ev)
    clicked = False
    for b in dlg.descendants(control_type="Button"):
        if (b.window_text() or "").strip() in ("Save", "&Save"):
            b.click_input()
            clicked = True
            break
    ev.append(f"clicked the Save button by role: {clicked}")
    time.sleep(2.0)
    if os.path.exists(endpoint):
        return True, ev

    # Windows refuses a name it does not like with a modal box on top of the dialog,
    # and every later call then fails against a dialog it cannot reach. Clear it, say
    # what it said, and try once more with the absolute path.
    refused = _error_dialog(list((others or _other_dialogs)()))
    if refused is not None:
        try:
            texts = " ".join((t.window_text() or "") for t in refused.descendants(control_type="Text"))
        except Exception:
            texts = ""
        ev.append(f"windows refused the name: {texts.strip()[:200]}")
        for b in refused.descendants(control_type="Button"):
            if (b.window_text() or "").strip() in ("OK", "&OK"):
                try:
                    b.click_input()
                except Exception as exc:
                    ev.append(f"could not dismiss the refusal: {type(exc).__name__}: {exc}")
                break
        time.sleep(1.0)
        try:
            _put_path(target, path, ev)
            for b in dlg.descendants(control_type="Button"):
                if (b.window_text() or "").strip() in ("Save", "&Save"):
                    b.click_input()
                    break
            time.sleep(2.0)
        except Exception as exc:
            ev.append(f"the retry did not get through: {type(exc).__name__}: {exc}")
        if os.path.exists(endpoint):
            return True, ev
    # a second dialog may be asking to confirm the format
    for w in (others or _other_dialogs)():
        try:
            t = w.window_text() or ""
        except Exception:
            continue
        if "Notepad" in t or "Save" in t:
            continue
        buttons = [(b.window_text() or "").strip() for b in w.descendants(control_type="Button")]
        if buttons:
            ev.append(f"dialog {t!r} buttons: {buttons}")
            for b in w.descendants(control_type="Button"):
                if (b.window_text() or "").strip() in ("Yes", "&Yes", "Save", "OK"):
                    b.click_input()
                    ev.append("answered the format dialog")
                    time.sleep(2.0)
                    break
            break
    return os.path.exists(endpoint), ev
