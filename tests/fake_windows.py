"""A stand-in for a small Windows app, used to test the Windows executor.

It is not Windows and it does not pretend to be: it answers the same driver
interface with a UI-Automation-shaped tree, so the code above the driver -
mapping, enrichment, planning, execution, verification - runs for real.
"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw

from aphone.backends.windows import WinNode
from sim import theme as T

W, H = 1280, 800


class FakeNotepadDriver:
    """A window with a menu bar, a document and a status bar."""

    def __init__(self):
        self.doc_text = ""
        self.focused = False
        self.title = "مفكرة - بدون عنوان"
        self.clicks: list[tuple[int, int]] = []
        self.typed: list[str] = []
        self.keys: list[str] = []

    # ---------------------------------------------------------------- tree
    def foreground_tree(self) -> WinNode:
        doc = WinNode(
            control_type="Edit", name="", automation_id="15",
            bounds=(0, 120, W, 700), focusable=True, focused=self.focused,
            value=self.doc_text,
        )
        menu = WinNode(control_type="MenuBar", name="", automation_id="MenuBar",
                       bounds=(0, 60, W, 110), children=[
                           WinNode(control_type="MenuItem", name="ملف", bounds=(1120, 62, 1240, 106),
                                   focusable=True),
                           WinNode(control_type="MenuItem", name="تحرير", bounds=(990, 62, 1110, 106),
                                   focusable=True),
                           WinNode(control_type="MenuItem", name="تنسيق", bounds=(860, 62, 980, 106),
                                   focusable=True),
                       ])
        status = WinNode(control_type="StatusBar", name=f"الأسطر: {max(1, self.doc_text.count(chr(10)) + 1)}",
                         automation_id="StatusBar", bounds=(0, 720, W, 780))
        return WinNode(
            control_type="Window", name=self.title, automation_id="Notepad",
            bounds=(0, 0, W, H), focusable=True, children=[menu, doc, status],
        )

    def window_title(self) -> str:
        return self.title

    # -------------------------------------------------------------- actions
    def click(self, x: int, y: int) -> None:
        self.clicks.append((x, y))
        self.focused = 0 <= x <= W and 120 <= y <= 700

    def type_text(self, text: str) -> None:
        if not self.focused:
            return
        self.typed.append(text)
        self.doc_text += text
        self.title = "مفكرة - غير محفوظ"

    def press(self, key: str) -> None:
        self.keys.append(key)
        if key == "esc":
            self.focused = False

    def scroll(self, direction: str) -> None:
        pass

    def size(self) -> tuple[int, int]:
        return (W, H)

    def focused_value(self) -> str:
        """What the focused control says it holds - the driver's read, not the device's."""
        return self.doc_text if self.focused else ""

    # ------------------------------------------------------------ screenshot
    def screenshot(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        img = Image.new("RGB", (W, H), "#F3F3F3")
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, 58), fill="#202020")
        T.mixed_text(d, (W - 20, 12), self.title, 26, fill="#FFFFFF", align="right")
        d.rectangle((0, 58, W, 116), fill="#F3F3F3")
        for label, x1 in (("ملف", 1120), ("تحرير", 990), ("تنسيق", 860)):
            T.mixed_text(d, (x1 + 60, 68), label, 24, fill="#1A1A1A", align="center")
        d.rectangle((0, 120, W, 700), fill="#FFFFFF")
        if self.doc_text:
            T.mixed_text(d, (W - 30, 150), self.doc_text, 30, fill="#111111", align="right")
        elif not self.focused:
            T.mixed_text(d, (W - 30, 150), "اكتب هنا", 28, fill="#999999", align="right")
        d.rectangle((0, 720, W, 780), fill="#EFEFEF")
        T.mixed_text(d, (W - 20, 736), f"الأسطر: {max(1, self.doc_text.count(chr(10)) + 1)}", 22,
                     fill="#555555", align="right")
        img.save(path)
