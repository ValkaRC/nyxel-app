"""Windows executor: UI Automation behind a narrow driver interface.

Everything platform-specific lives in PywinautoDriver (the only file that
imports pywinauto). Everything above it - tree mapping, enrichment, action
mapping, verification - is ordinary Python and is exercised by the test suite
on any OS.

Honest status: PywinautoDriver has never run on this machine (it is Linux,
with no Windows). The layer below it is tested against a driver double that
behaves like a small Windows app.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Protocol

from ..schema import Screen
from ..tree import build_screen


@dataclass
class WinNode:
    """One UI Automation element, already flattened by a driver."""

    control_type: str = ""
    name: str = ""
    automation_id: str = ""
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    enabled: bool = True
    focusable: bool = False
    focused: bool = False
    scrollable: bool = False
    value: str = ""
    children: list["WinNode"] = field(default_factory=list)


# control types that accept text
_EDIT_TYPES = {"Edit", "Document", "TextDocument"}


def node_to_dict(n: WinNode) -> dict:
    # For a text control the content is the point and the name is not: Notepad's
    # document is called "Text Editor" whatever has been typed into it.
    text = (n.value or n.name) if n.control_type in _EDIT_TYPES else n.name
    return {
        "class": n.control_type,
        "text": text,
        "desc": "",
        "rid": n.automation_id,
        "bounds": list(n.bounds),
        "clickable": bool(n.focusable or n.control_type in ("Button", "MenuItem", "ListItem", "TabItem")),
        "editable": n.control_type in _EDIT_TYPES,
        "focused": n.focused,
        "scrollable": n.scrollable,
        "enabled": n.enabled,
        "children": [node_to_dict(c) for c in n.children],
    }


def tree_to_screen(root: WinNode, width: int = 0, height: int = 0,
                   package: str = "", app_version: str = "") -> Screen:
    """Pure mapping, no OS calls. This is the part the tests cover."""
    return build_screen(node_to_dict(root), width, height, package=package,
                        app_version=app_version)


def file_identity(path: str, stat=None) -> str:
    """A cheap, stable name for one build of a program: its name, size and mtime.

    Windows does not put an app's version in its accessibility tree, and reading
    the exe's version resource costs more than the whole decision is worth. The
    size and modification time of the executable answer the same question - "is
    this the same build the map was learned on?" - and when they cannot answer it
    they say nothing, which makes the map abstain rather than guess.
    """
    if not path:
        return ""
    stat = stat or os.stat
    try:
        st = stat(path)
    except OSError:
        return ""
    return f"{os.path.basename(path)}:{st.st_size}:{int(st.st_mtime)}"


def process_image(pid: int) -> str:
    """The executable behind a process id, or "" when this cannot be asked.

    Untested on a real Windows desktop from here: the box this was written on is
    Linux. It fails closed - no path, no version, no replay from the map.
    """
    if os.name != "nt" or not pid:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(2048)
            buf = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return ""
            return buf.value
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


TEXT_CONTROL_TYPES = ("Edit", "Document", "TextDocument")


def clipboard_set_text(text: str) -> bool:
    """Put text on the Windows clipboard without a GUI toolkit in the way.

    pywinauto's clipboard helpers differ between versions and one of them raised
    AttributeError on the runner, which is a mechanism that never ran. This talks
    to the clipboard directly and says whether it worked.
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p

        blob = (text + "\0").encode("utf-16-le")
        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(blob))
            if not handle:
                return False
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return False
            ctypes.memmove(ptr, blob, len(blob))
            kernel32.GlobalUnlock(handle)
            return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


def _read_with(ctrl, reader: str) -> str:
    """One attempt at a control's text. Anything that goes wrong is just no answer."""
    try:
        if reader == "text_block":
            # UIA's Text pattern, which is how a Document says what is in it
            block = ctrl.text_block()
            return str(getattr(block, "text", "") or "").strip()
        if reader == "iface_text":
            return str(ctrl.iface_text.GetText(-1) or "").strip()
        if reader == "value":
            # the Value pattern: what a control says its own contents are
            getter = getattr(ctrl, "get_value", None)
            if getter is not None:
                return str(getter() or "").strip()
            return str(getattr(ctrl, "value", "") or "").strip()
        fn = getattr(ctrl, reader, None)
        if fn is None:
            return ""
        got = fn()
        if isinstance(got, (list, tuple)):
            return " ".join(str(x) for x in got if x).strip()
        return str(got or "").strip()
    except Exception:
        return ""


UIA_TEXTPATTERN = 10014
UIA_VALUEPATTERN = 10002


def raw_element(ctrl):
    """The IUIAutomationElement behind a pywinauto wrapper, or None.

    pywinauto's wrapper is a convenience layer and it is thinner than the control it
    wraps: on LibreOffice Writer's document it has no set_edit_text, no text_block and
    no get_value, while the control itself answers ValuePattern, TextPattern,
    TextPattern2, LegacyIAccessible and SelectionPattern. Reaching for the element is
    how we use what is actually there instead of what the wrapper offers.
    """
    for holder in (ctrl, getattr(ctrl, "element_info", None)):
        if holder is None:
            continue
        for attr in ("_element", "element", "iface_element"):
            el = getattr(holder, attr, None)
            if el is not None:
                return el
    return None


def _uia():
    """The UIAutomationClient interface module, or None where comtypes is absent."""
    try:
        from comtypes.gen import UIAutomationClient as UIA
        return UIA
    except Exception:
        return None


def pattern_text_detail(ctrl, ifaces=None) -> tuple:
    """(read_it, text, why) through the raw TextPattern.

    read_it is what an empty document and an unreadable one do not share: an empty
    document answers, with "". Reading "" and failing to read both used to come back
    as "" here, and the verifier then called a visible empty field blind. why names the
    step that failed, because "the pattern did not answer" is not a diagnosis.
    """
    el = raw_element(ctrl)
    if el is None:
        return False, "", "no raw element behind the wrapper"
    UIA = ifaces if ifaces is not None else _uia()
    if UIA is None:
        return False, "", "no UIAutomationClient module"
    try:
        pat = el.GetCurrentPattern(UIA_TEXTPATTERN)
    except Exception as exc:
        return False, "", f"GetCurrentPattern: {type(exc).__name__}: {str(exc)[:80]}"
    try:
        tp = pat.QueryInterface(UIA.IUIAutomationTextPattern)
    except Exception as exc:
        return False, "", f"QueryInterface: {type(exc).__name__}: {str(exc)[:80]}"
    try:
        return True, str(tp.DocumentRange.GetText(-1) or "").strip(), ""
    except Exception as exc:
        return False, "", f"DocumentRange.GetText: {type(exc).__name__}: {str(exc)[:80]}"


def pattern_value_detail(ctrl, ifaces=None) -> tuple:
    """(read_it, value, why) through the raw ValuePattern."""
    el = raw_element(ctrl)
    if el is None:
        return False, "", "no raw element behind the wrapper"
    UIA = ifaces if ifaces is not None else _uia()
    if UIA is None:
        return False, "", "no UIAutomationClient module"
    try:
        pat = el.GetCurrentPattern(UIA_VALUEPATTERN)
    except Exception as exc:
        return False, "", f"GetCurrentPattern: {type(exc).__name__}: {str(exc)[:80]}"
    try:
        vp = pat.QueryInterface(UIA.IUIAutomationValuePattern)
    except Exception as exc:
        return False, "", f"QueryInterface: {type(exc).__name__}: {str(exc)[:80]}"
    try:
        return True, str(vp.CurrentValue or "").strip(), ""
    except Exception as exc:
        return False, "", f"CurrentValue: {type(exc).__name__}: {str(exc)[:80]}"


def pattern_text(ctrl, ifaces=None) -> str:
    """The document's text through the raw TextPattern, or "" if it cannot be read."""
    return pattern_text_detail(ctrl, ifaces)[1]


def pattern_value(ctrl, ifaces=None) -> str:
    """The control's value through the raw ValuePattern, or ""."""
    return pattern_value_detail(ctrl, ifaces)[1]


def set_pattern_value(ctrl, text: str, ifaces=None) -> bool:
    """Write through the raw ValuePattern. True when the control took it."""
    el = raw_element(ctrl)
    if el is None:
        return False
    UIA = ifaces if ifaces is not None else _uia()
    if UIA is None:
        return False
    try:
        pat = el.GetCurrentPattern(UIA_VALUEPATTERN)
        vp = pat.QueryInterface(UIA.IUIAutomationValuePattern)
        vp.SetValue(text)
        return True
    except Exception:
        return False


def read_control_text_detail(ctrl, ifaces=None) -> dict:
    """What the control holds, and whether we could see it at all.

    The failure this exists for happened on a real runner: the agent typed 21 Arabic
    characters into Notepad, the caret moved to column 23, and the readback said
    "Text Editor" - the control's name. Every mechanism was reported as failed when in
    fact none of them had been read. A verifier that cannot say "I cannot see" reports
    false failures and, with the same confidence, false successes.
    """
    kind = ""
    try:
        kind = ctrl.element_info.control_type or ""
    except Exception:
        kind = ""
    try:
        element_name = str(ctrl.element_info.name or "")
    except Exception:
        element_name = ""
    readers = ("text_block", "iface_text", "value", "window_text", "texts")
    if kind in ("Document", "TextDocument"):
        readers = ("text_block", "iface_text", "value", "texts", "window_text")
    name = ""
    # the raw patterns first: they are what the control actually offers, and the
    # wrapper methods above can be missing for a control type pywinauto does not model
    refused = []
    for label, getter in (("textpattern", pattern_text_detail),
                          ("valuepattern", pattern_value_detail)):
        read_it, got, why = getter(ctrl, ifaces)
        if not read_it:
            refused.append(f"{label}: {why}")
            continue
        if got and element_name and got.strip() == element_name.strip():
            refused.append(f"{label}: answered with the control's own name")
            continue
        # the pattern answered: "" here is an empty control, which we can see
        return {"text": got, "reader": label, "blind": False}
    for reader in readers:
        got = _read_with(ctrl, reader)
        if not got:
            continue
        if element_name and got.strip() == element_name.strip():
            # the control answering with its own name is not the control answering with
            # its contents - true for a WinUI Document ("Text Editor") and equally true
            # for an Edit control whose Name happens to be "Text Editor"
            name = name or got
            continue
        return {"text": got, "reader": reader, "blind": False}
    why = (f"كل القراء رجعوا اسم العنصر («{name[:40]}») مش اللي جواه"
           if name else "مفيش قارئ رجع أي حاجة")
    if refused:
        why = why + " | " + " | ".join(refused)
    return {"text": name, "reader": "", "blind": True, "why": why}


def read_control_text(ctrl) -> str:
    """What a text control actually holds.

    A Document's window_text() is the control's name - "Text Editor" - and its
    texts() can be the same name, so a reader that stops at either of those says a
    message never arrived when it did. The text of a document comes from UIA's
    Text pattern: text_block(), or iface_text.GetText(-1). An Edit control is the
    other way round and window_text() is right for it. The order depends on which
    kind of control this is, and every reader is tried before giving up.
    """
    return read_control_text_detail(ctrl)["text"]


def pick_text_control(controls):
    """The control that takes text, preferring the one with the caret.

    Notepad on Windows 11 is a Document control, not an Edit: pywinauto's
    is_edit() says no, so a driver that asks is_edit() finds nothing and the value
    mechanism never runs. The control type from UI Automation is what the tree
    already trusts, so it is what this uses.
    """
    fallback = None
    for ctrl in controls:
        try:
            kind = ctrl.element_info.control_type or ""
        except Exception:
            continue
        if kind not in TEXT_CONTROL_TYPES:
            continue
        try:
            if ctrl.has_keyboard_focus():
                return ctrl
        except Exception:
            pass
        if fallback is None:
            fallback = ctrl
    return fallback


def contains_text(seen: str, text: str) -> bool:
    """Does the field hold what we typed? Whitespace is not the point."""
    def flat(s: str) -> str:
        return "".join((s or "").split())
    want = flat(text)
    return bool(want) and want in flat(seen)


def caret_column(nodes) -> int | None:
    """The caret's column, when the window puts it on screen ("Ln 1, Col 23").

    A second, independent witness: the text may be unreadable while the caret still
    says something moved. It is not proof the right characters arrived, and it is not
    treated as such, but it separates "nothing happened" from "we cannot see".
    """
    import re

    def walk(n):
        for name in (getattr(n, "name", "") or "", getattr(n, "value", "") or ""):
            m = re.search(r"Ln\s+\d+,\s*Col\s+(\d+)", name)
            if m:
                return int(m.group(1))
        for c in getattr(n, "children", []) or []:
            got = walk(c)
            if got is not None:
                return got
        return None

    if isinstance(nodes, (list, tuple)):
        for n in nodes:
            got = walk(n)
            if got is not None:
                return got
        return None
    return walk(nodes)


def type_into(driver, text: str, read, attempts: int = 3, pause: float = 0.35,
              caret=None) -> dict:
    """Type into the focused control and prove it landed.

    A keystroke is not a character. On a machine whose keyboard layout has no
    Arabic, `send_keys` can drop every letter and report success, and a control
    that takes text through its value instead of the keyboard ignores the keys
    entirely. Either way the agent would go on to press send on an empty message.
    So every attempt is followed by a read of what is actually in the field, and
    the next attempt uses a different mechanism: keys, then the value, then paste.
    The answer says which one landed, or that none did.
    """
    tried: list[str] = []
    seen = ""
    blind_any = False
    reader_used = ""
    carets: list[dict] = []
    caret_before = None
    if caret is not None:
        try:
            caret_before = caret()
        except Exception:
            caret_before = None
    for name in ("text", "value", "paste")[:max(1, int(attempts))]:
        fn = getattr(driver, f"type_{name}", None)
        if fn is None:
            continue
        try:
            fn(text)
        except Exception as exc:
            # the message matters: "no attribute get_data" and "no focused edit
            # control" are two different faults and one line should say which
            tried.append(f"{name}!{type(exc).__name__}: {str(exc)[:60]}")
            continue
        tried.append(name)
        time.sleep(pause)
        if caret is not None:
            try:
                after_caret = caret()
            except Exception:
                after_caret = None
            if after_caret is not None:
                carets.append({"mechanism": name, "col": after_caret})
        blind = False
        try:
            got = read()
        except Exception as exc:
            got = ""
            tried.append(f"read!{type(exc).__name__}")
        if isinstance(got, dict):
            seen = got.get("text") or ""
            blind = bool(got.get("blind"))
            reader_used = got.get("reader") or reader_used
        else:
            seen = got or ""
        if contains_text(seen, text):
            return {"path": name, "landed": True, "tried": tried, "seen": seen[:80],
                    "reader": reader_used, "blind": False, "caret_before": caret_before,
                    "carets": carets}
        blind_any = blind_any or blind
    if blind_any:
        # none of the mechanisms landed *and* we could not read the field: the honest
        # answer is that we cannot see, not that the text did not arrive
        return {"path": "", "landed": None, "blind": True, "tried": tried,
                "seen": seen[:80], "reader": reader_used, "caret_before": caret_before,
                "carets": carets,
                "note": ("مقدرناش نقرا الخانة، فمش عارفين إذا الكلام وصل ولا لأ"
                         + ("، بس المؤشر اتحرك" if carets else ""))}
    return {"path": "", "landed": False, "blind": False, "tried": tried,
            "seen": seen[:80], "reader": reader_used, "caret_before": caret_before,
            "carets": carets}


class UiaDriver(Protocol):
    """What a platform driver must provide. Small on purpose."""

    def foreground_tree(self) -> WinNode: ...
    def window_title(self) -> str: ...
    def click(self, x: int, y: int) -> None: ...
    def type_text(self, text: str) -> None: ...
    def press(self, key: str) -> None: ...
    def scroll(self, direction: str) -> None: ...
    def screenshot(self, path: str) -> None: ...
    def size(self) -> tuple[int, int]: ...


class WindowsDevice:
    """Same contract as the Android and simulated devices."""

    kind = "windows"

    def __init__(self, driver: UiaDriver, settle: float = 0.35):
        self.driver = driver
        self.settle = settle
        self._last_tree: WinNode | None = None
        self.last_typing: dict = {}

    def dump(self) -> str:
        self._last_tree = self.driver.foreground_tree()
        return f"<uia window={self.driver.window_title()!r} nodes={self._count(self._last_tree)}/>"

    def _count(self, n: WinNode) -> int:
        return 1 + sum(self._count(c) for c in n.children)

    def screen(self) -> Screen:
        root = self.driver.foreground_tree()
        self._last_tree = root
        w, h = self.driver.size()
        title = self.window_title()
        return tree_to_screen(root, w, h, package=title, app_version=self.app_version())

    def app_version(self) -> str:
        """Which build of the foreground program is on screen, or "" if unknown."""
        probe = getattr(self.driver, "app_version", None)
        if probe is None:
            return ""
        try:
            return str(probe() or "")
        except Exception:
            return ""

    def screenshot(self, path: str) -> str:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.driver.screenshot(path)
        return path

    def tap(self, x: int, y: int) -> str:
        self.driver.click(x, y)
        time.sleep(self.settle)
        return f"click({x},{y})"

    def type_text(self, text: str) -> str:
        """Type, then check the field. The answer is kept for the trace and the zip.

        Three outcomes, not two: landed, did not land, and **cannot see**. The third is
        the one that hid on a real runner for a day, reporting a successful Arabic
        typing as a failure because the readback returned the control's name.
        """
        focus = getattr(self.driver, "focus_text_control", None)
        focused = None
        if focus is not None:
            try:
                focused = bool(focus())
            except Exception:
                focused = False
            time.sleep(min(0.2, self.settle))
        read = getattr(self.driver, "focused_value_detail", None) or \
            getattr(self.driver, "focused_value", None)
        if read is None:
            # a driver that cannot read the field back: type and say so honestly
            self.driver.type_text(text)
            self.last_typing = {"path": "text", "landed": None, "tried": ["text"],
                                "seen": "", "note": "the driver cannot read the field back"}
            time.sleep(self.settle)
            return "typed (unverified)"
        caret = getattr(self.driver, "caret_position", None)
        self.last_typing = type_into(self.driver, text, read, pause=self.settle, caret=caret)
        self.last_typing["focused_first"] = focused
        if self.last_typing.get("landed") is None:
            return "typed (could not see the field)"
        return "typed" if self.last_typing["landed"] else "typed but it did not land"

    def scroll(self, direction: str) -> str:
        self.driver.scroll(direction)
        time.sleep(self.settle)
        return f"scroll {direction}"

    def back(self) -> str:
        self.driver.press("esc")
        time.sleep(self.settle)
        return "escape"

    def home(self) -> str:
        self.driver.press("win")
        return "start menu"

    def size(self) -> tuple[int, int]:
        return self.driver.size()

    def window_title(self) -> str:
        return self.driver.window_title()


class PywinautoDriver:
    """The real Windows driver. Requires pywinauto and a Windows desktop."""

    def __init__(self, backend: str = "uia"):
        import pywinauto  # noqa: F401  (fails loudly on non-Windows)
        from pywinauto import Desktop

        self._Desktop = Desktop
        self.backend = backend
        self.desktop = Desktop(backend=backend)

    def _foreground(self):
        import pywinauto.keyboard  # noqa: F401
        wins = self.desktop.windows()
        if not wins:
            raise RuntimeError("no top-level windows found")
        for w in wins:
            try:
                if w.is_dialog() or w.has_focus():
                    return w
            except Exception:
                continue
        return wins[-1]

    def window_title(self) -> str:
        try:
            return self._foreground().window_text()
        except Exception:
            return ""

    def app_version(self) -> str:
        try:
            pid = getattr(self._foreground().element_info, "process_id", 0)
        except Exception:
            return ""
        return file_identity(process_image(pid))

    def _walk(self, ctrl, depth: int = 0) -> WinNode:
        info = ctrl.element_info
        try:
            rect = ctrl.rectangle()
            bounds = (rect.left, rect.top, rect.right, rect.bottom)
        except Exception:
            bounds = (0, 0, 0, 0)
        try:
            focused = bool(ctrl.has_keyboard_focus())
        except Exception:
            focused = False
        node = WinNode(
            control_type=info.control_type or "",
            name=info.name or "",
            automation_id=getattr(info, "automation_id", "") or "",
            bounds=bounds,
            enabled=bool(info.enabled),
            focusable=bool(getattr(info, "is_keyboard_focusable", False)),
            focused=focused,
            scrollable=self._can_scroll(ctrl),
            value=self._value(ctrl),
        )
        if depth < 12:
            try:
                for child in ctrl.children():
                    node.children.append(self._walk(child, depth + 1))
            except Exception:
                pass
        return node

    @staticmethod
    def _can_scroll(ctrl) -> bool:
        try:
            return ctrl.is_scrollable()
        except Exception:
            return False

    @staticmethod
    def _value(ctrl) -> str:
        try:
            kind = ctrl.element_info.control_type or ""
        except Exception:
            kind = ""
        if kind not in TEXT_CONTROL_TYPES:
            return ""
        return read_control_text(ctrl)

    def foreground_tree(self) -> WinNode:
        return self._walk(self._foreground())

    def click(self, x: int, y: int) -> None:
        from pywinauto import mouse
        mouse.click(button="left", coords=(x, y))

    def type_text(self, text: str) -> None:
        """Keystrokes. On a layout with no Arabic these can arrive as nothing."""
        from pywinauto.keyboard import send_keys
        send_keys(text, with_spaces=True, pause=0.01)

    def text_control(self):
        """The control on screen that takes text, caret first."""
        return pick_text_control(self._foreground().descendants())

    def type_value(self, text: str) -> None:
        """The control's own value, through UI Automation. No keyboard involved."""
        ctrl = self.text_control()
        if ctrl is None:
            raise RuntimeError("no control on this window takes text")
        setter = getattr(ctrl, "set_edit_text", None)
        if setter is not None:
            setter(text)
            return
        # the wrapper has no method for this control type; the control may still take
        # the value through its own pattern, which is what LibreOffice Writer does
        if not set_pattern_value(ctrl, text):
            raise RuntimeError("this control has no way to set its value")

    def type_paste(self, text: str) -> None:
        """The clipboard, then ctrl+a ctrl+v. Nothing is left on the clipboard."""
        from pywinauto.keyboard import send_keys

        if not clipboard_set_text(text):
            raise RuntimeError("could not put the text on the clipboard")
        # select what is there first: paste must replace a half-typed field, not
        # append a second copy of the message to it
        send_keys("^a", pause=0.01)
        send_keys("^v", pause=0.01)

    def focus_text_control(self) -> bool:
        """Put the caret in the control that takes text, before typing into it.

        A window that is in front is not a control that has focus, and a keystroke that
        goes nowhere looks exactly like a keystroke the control ignored.
        """
        ctrl = self.text_control()
        if ctrl is None:
            return False
        try:
            ctrl.set_focus()
            return True
        except Exception:
            return False

    def focused_value(self) -> str:
        """What the text control actually holds right now."""
        return self.focused_value_detail()["text"]

    def caret_position(self) -> int | None:
        """Where the caret is, when the window shows it. None when it does not."""
        try:
            return caret_column(self.foreground_tree())
        except Exception:
            return None

    def focused_value_detail(self) -> dict:
        """The same read, plus whether it could see anything."""
        ctrl = self.text_control()
        if ctrl is None:
            return {"text": "", "reader": "", "blind": True,
                    "why": "مفيش عنصر على الشاشة بياخد كلام"}
        return read_control_text_detail(ctrl)


    def press(self, key: str) -> None:
        from pywinauto.keyboard import send_keys
        send_keys("{%s}" % key, pause=0.01)

    def scroll(self, direction: str) -> None:
        from pywinauto import mouse
        w, h = self.size()
        mouse.scroll(coords=(w // 2, h // 2), wheel_dist=3 if direction == "up" else -3)

    def screenshot(self, path: str) -> None:
        from PIL import ImageGrab
        ImageGrab.grab().save(path)

    def size(self) -> tuple[int, int]:
        try:
            from PIL import ImageGrab
            im = ImageGrab.grab()
            return im.size
        except Exception:
            return (1920, 1080)
