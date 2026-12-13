"""The window: one screen, Arabic first, that shows what the agent is actually doing.

Rules kept from the approved design: paper is the canvas, panels separate by a
hairline and space instead of a shadow, one ink and one teal, Cairo for every
word, and technical values in a mono face so they read as evidence rather than
prose.

Two rules are not about looks. A step is ticked only when the engine read
something back, and a step that failed says why and stays on the screen. The
microphone button never shows a listening state the machine cannot back up: it
has three states and says which one it is in.

Nothing here imports the engine. The window is handed an object with a `run`
method and a status dict, so the same file can be drawn on a machine with no
model and no desktop, which is how its pictures are taken in CI.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time

import numpy as np

from PySide6.QtCore import QObject, QRectF, QSize, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

# ---------------------------------------------------------------- the palette
PAPER = "#F3ECDA"
SURFACE = "#F8F1DE"
SURFACE_2 = "#FCF7E9"
SUNKEN = "#EDE4D0"
HAIR = "#D9CFB7"
HAIR_2 = "#E5DCC8"
HAIR_STRONG = "#C3B79B"
INK = "#0C0C0A"
DIM = "#6A6353"
DIMMER = "#8C8471"
TEAL = "#57C8C6"
DEEP = "#3E7467"
WAIT = "#8A5E0F"
WAIT_TINT = "#F5E8C8"
FAIL = "#A33A2A"
FAIL_TINT = "#F4DED6"
OK_TINT = "#E2EDE6"

FAMILY = "Cairo"
MONO_FAMILIES = ("IBM Plex Mono", "Consolas", "Cascadia Mono", "DejaVu Sans Mono",
                 "Liberation Mono", "Courier New")

FONT_FILES = ("cairo-400.ttf", "cairo-500.ttf", "cairo-600.ttf", "cairo-700.ttf")


def _font_dirs():
    """Where the bundled Cairo files can be, from source and from the frozen build."""
    here = os.path.dirname(os.path.abspath(__file__))
    up = os.path.dirname(here)
    return [os.path.join(up, "fonts"), os.path.join(here, "fonts"),
            os.path.join(up, "packaging", "fonts")]


def load_fonts() -> str:
    """Register Cairo and return the family name Qt gave it."""
    global FAMILY
    for d in _font_dirs():
        first = os.path.join(d, "cairo-400.ttf")
        if not os.path.exists(first):
            continue
        for name in FONT_FILES:
            path = os.path.join(d, name)
            if os.path.exists(path):
                QFontDatabase.addApplicationFont(path)
        fams = QFontDatabase.families()
        for f in ("Cairo", "Cairo SemiBold", "Cairo Regular"):
            if f in fams:
                FAMILY = "Cairo"
                return FAMILY
    # no bundled file: the system may still have it, and if it does not, Qt's
    # default face still shapes Arabic - the window keeps working, it just stops
    # looking like the design
    FAMILY = "Cairo" if "Cairo" in QFontDatabase.families() else QApplication.font().family()
    return FAMILY


def mono_family() -> str:
    fams = set(QFontDatabase.families())
    for f in MONO_FAMILIES:
        if f in fams:
            return f
    return "monospace"


def f(size: float, weight: int = 400) -> QFont:
    font = QFont(FAMILY, size)
    font.setWeight(QFont.Weight(weight))
    return font


def mono(size: float) -> QFont:
    font = QFont(mono_family(), size)
    return font


# ------------------------------------------------------------------- the parts

class Hairline(QFrame):
    def __init__(self, vertical: bool = False, length: int = 0):
        super().__init__()
        if vertical:
            self.setFixedSize(1, length or 14)
            self.setStyleSheet(f"background:{HAIR};")
        else:
            self.setFixedHeight(1)
            self.setStyleSheet(f"background:{HAIR};")


class Wordmark(QWidget):
    """Nyxel, in Cairo, with the N in the deep teal. The mark is the letter."""

    def __init__(self, size: int = 17, parent=None):
        super().__init__(parent)
        self._size = size
        self.setFixedHeight(int(size * 1.6))
        self.setMinimumWidth(int(size * 4.2))

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        font = f(self._size, 600)
        p.setFont(font)
        n_w = p.fontMetrics().horizontalAdvance("N")
        p.setPen(QColor(DEEP))
        p.drawText(0, int(self._size * 1.22), "N")
        p.setPen(QColor(INK))
        p.drawText(n_w, int(self._size * 1.22), "yxel")
        p.end()

    def sizeHint(self):
        return QSize(int(self._size * 4.4), int(self._size * 1.6))


def _why_arabic(st: dict) -> str:
    """The reason the microphone cannot be used, in his language, not the log's."""
    from .ui_engine import voice_sentence
    said = voice_sentence(st)
    if said:
        return said
    if st.get("enrol_ready") is False:
        return "التسجيل الصوتي مش متسطّب على الجهاز ده. اكتب أمرك تحت."
    mic = (st.get("mic_why") or "").lower()
    voice = (st.get("voice_why") or "").lower()
    if "no input device" in mic or "no audio device" in mic:
        return "مفيش ميكروفون متوصل بالجهاز. اكتب أمرك تحت."
    if "sounddevice" in mic:
        return "برنامج الصوت مش جوه النسخة دي. اكتب أمرك تحت."
    if not st.get("voice") or "vosk" in voice or "model" in voice:
        return "موديل التعرف على الكلام مش موجود. اكتب أمرك تحت."
    return "الصوت مش متاح على الجهاز ده. اكتب أمرك تحت."


class MicButton(QWidget):
    """The centre of the window, and the one control that must not lie.

    Three honest states:
      working      a real microphone and a real recogniser are there
      needs_voice  the recogniser is there but it has not heard his voice yet
      unavailable  there is no microphone or no recogniser on this machine
    The rings only move while a listening session is actually open.
    """

    clicked = Signal()

    def __init__(self, state: str = "unavailable", parent=None):
        super().__init__(parent)
        self.state = state
        self._listening = False
        self._phase = 0.0
        self._level = 0.0
        self._hover = False
        self.setFixedSize(118, 118)
        self.setCursor(Qt.PointingHandCursor if state == "working" else Qt.ArrowCursor)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str):
        if state == self.state:
            return
        self.state = state
        self.setCursor(Qt.PointingHandCursor if state == "working" else Qt.ArrowCursor)
        self.update()

    def is_listening(self) -> bool:
        return bool(self._listening)

    def set_level(self, dbfs: float) -> None:
        """The ring follows the level, so it is a meter and not an animation."""
        try:
            self._level = max(0.0, min(1.0, (float(dbfs) + 60.0) / 45.0))
        except Exception:                                # noqa: BLE001
            self._level = 0.0
        self.update()

    def set_listening(self, on: bool):
        if on == self._listening:
            return
        self._listening = on
        if on:
            self._timer.start(50)
        else:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.06) % 1.0
        self.update()

    def enterEvent(self, _e):
        self._hover = True
        self.update()

    def leaveEvent(self, _e):
        self._hover = False
        self.update()

    def mousePressEvent(self, event):
        if self.state == "working" and event.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        cx, cy = w / 2.0, self.height() / 2.0
        r = 44.0

        if self._listening:
            # the rings carry the level: bright and wide when he is speaking, faint when the
            # room is quiet, so he can tell a live microphone from a dead one at a glance
            lvl = self._level
            for i, lag in enumerate((0.0, 0.34, 0.68)):
                phase = (self._phase + lag) % 1.0
                ring_r = r + 6 + phase * (26 + 10 * lvl) + 4 * lvl
                alpha = int((40 + 110 * lvl) * (1.0 - phase))
                pen = QPen(QColor(87, 200, 198, alpha))
                pen.setWidthF(1.5 + 2.5 * lvl)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2))

        # the disc
        if self.state == "working":
            fill = QColor(DEEP) if self._listening else QColor(INK)
            if self._hover and not self._listening:
                fill = QColor("#1B1B17")
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))
            glyph = QColor(PAPER)
        elif self.state == "needs_voice":
            pen = QPen(QColor(HAIR_STRONG))
            pen.setWidthF(1.6)
            p.setPen(pen)
            p.setBrush(QColor(SURFACE_2))
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))
            glyph = QColor(INK)
        else:
            pen = QPen(QColor(HAIR))
            pen.setWidthF(1.2)
            p.setPen(pen)
            p.setBrush(QColor(SURFACE))
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))
            glyph = QColor(DIMMER)

        # the microphone itself: a capsule, a stand, a foot
        p.setPen(Qt.NoPen)
        p.setBrush(glyph)
        cap_w, cap_h = 15.0, 26.0
        p.drawRoundedRect(QRectF(cx - cap_w / 2, cy - 19, cap_w, cap_h), cap_w / 2, cap_w / 2)
        pen = QPen(glyph)
        pen.setWidthF(2.0)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(cx - 13, cy - 9, 26, 24), 180 * 16, 180 * 16)
        p.drawLine(int(cx), int(cy + 15), int(cx), int(cy + 21))
        p.drawLine(int(cx - 8), int(cy + 21), int(cx + 8), int(cy + 21))
        p.end()


class StepRow(QFrame):
    """One step: what it did, what it found, and whether it was proved."""

    def __init__(self, n: int, caption: str, parent=None):
        super().__init__(parent)
        self.n = n
        self.state = "running"          # running | ok | failed | pending
        self.setObjectName("step")
        self.setStyleSheet(
            f"#step{{background:{SURFACE};border:1px solid {HAIR_2};border-radius:9px;}}")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 11, 14, 12)
        outer.setSpacing(11)

        self.glyph = _Glyph(self)
        outer.addWidget(self.glyph, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        self.caption = QLabel(caption)
        self.caption.setFont(f(13.0, 600))
        self.caption.setStyleSheet(f"background:transparent;color:{INK};")
        self.caption.setWordWrap(True)
        col.addWidget(self.caption)

        self.evidence = QLabel("")
        self.evidence.setFont(mono(9.0))
        self.evidence.setStyleSheet(f"background:transparent;color:{DIM};")
        self.evidence.setWordWrap(True)
        self.evidence.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.evidence.setLayoutDirection(Qt.LeftToRight)
        self.evidence.hide()
        col.addWidget(self.evidence)

        self.note = QLabel("")
        self.note.setFont(f(10.5))
        self.note.setWordWrap(True)
        self.note.hide()
        col.addWidget(self.note)

        outer.addLayout(col, 1)

    def set_running(self):
        self.state = "running"
        self.glyph.state = "running"
        self.glyph.update()

    def set_done(self, ok: bool, evidence=(), note: str = "", verified=None,
                 verified_note: str = "", caption: str = "", detail: str = ""):
        if caption:
            self.caption.setText(caption)
        self.state = "ok" if ok else "failed"
        self.glyph.state = self.state
        self.glyph.update()
        if evidence:
            self.evidence.setText(" · ".join(str(e) for e in evidence))
            self.evidence.show()
        if note:
            self.note.setText(note)
            colour = FAIL if not ok else DEEP
            self.note.setStyleSheet(f"background:transparent;color:{colour};")
            self.note.show()
        if verified_note:
            self.note.setText(verified_note)
            self.note.setStyleSheet(
                f"background:transparent;color:{DEEP if verified else WAIT};")
            self.note.show()
        if detail:
            # the machine's own words, kept where they can be read but never the only thing
            # he sees: the caption and the note above say what to do about it
            self.setToolTip(str(detail))
        if not ok:
            self.caption.setStyleSheet(f"background:transparent;color:{FAIL};")
            self.setStyleSheet(
                f"#step{{background:{FAIL_TINT};border:1px solid #D7AC9E;border-radius:9px;}}")


class _Glyph(QWidget):
    """The tick, the cross, the turning ring, the waiting dot."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = "running"
        self._phase = 0.0
        self.setFixedSize(20, 20)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(60)

    def _tick(self):
        if self.state == "running":
            self._phase = (self._phase + 0.08) % 1.0
            self.update()
        elif self._timer.isActive():
            self._timer.stop()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx = cy = 10.0
        if self.state == "ok":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(OK_TINT))
            p.drawEllipse(QRectF(0.5, 0.5, 19, 19))
            pen = QPen(QColor(DEEP))
            pen.setWidthF(2.0)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            path = QPainterPath()
            path.moveTo(5.6, 10.4)
            path.lineTo(8.6, 13.4)
            path.lineTo(14.4, 6.9)
            p.drawPath(path)
        elif self.state == "failed":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#EBD3CB"))
            p.drawEllipse(QRectF(0.5, 0.5, 19, 19))
            pen = QPen(QColor(FAIL))
            pen.setWidthF(2.0)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(6.5, 6.5, 13.5, 13.5)
            p.drawLine(13.5, 6.5, 6.5, 13.5)
        else:
            pen = QPen(QColor(HAIR_STRONG))
            pen.setWidthF(1.6)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QRectF(2.5, 2.5, 15, 15))
            pen = QPen(QColor(TEAL if self.state == "running" else HAIR))
            pen.setWidthF(1.8)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            span = 100 * 16
            p.drawArc(QRectF(2.5, 2.5, 15, 15), int(-self._phase * 360 * 16), span)
        p.end()


class CommandLine(QFrame):
    """His words, kept on the screen after he sent them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cmd")
        self.setStyleSheet("#cmd{background:transparent;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 4, 2, 6)
        lay.setSpacing(2)
        tag = QLabel("أمرك")
        tag.setFont(f(9.5, 500))
        tag.setStyleSheet(f"color:{DIMMER};")
        lay.addWidget(tag)
        self.text = QLabel("")
        self.text.setFont(f(15.0, 600))
        self.text.setStyleSheet(f"color:{INK};")
        self.text.setWordWrap(True)
        lay.addWidget(self.text)

    def set_text(self, text: str):
        self.text.setText(text)


class Confirmer(QObject):
    """A safety question from the engine, asked in the window and nowhere else."""

    asked = Signal(str, str, str)

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self._done = threading.Event()
        self._answer = False
        self.asked.connect(self._ask, Qt.QueuedConnection)

    def __call__(self, category: str, label: str, word: str) -> bool:
        self._done.clear()
        self.asked.emit(str(category), str(label), str(word))
        if not self._done.wait(timeout=180):
            return False
        return self._answer

    @Slot(str, str, str)
    def _ask(self, category: str, label: str, word: str):
        try:
            self._answer = self.window.ask(category, label, word)
        finally:
            self._done.set()


# the dialog is Arabic; the engine speaks in category names, so they are said in Arabic
_CATEGORY_AR = {"close": "قفل برنامج", "system": "أمر الجهاز", "write": "كتابة ملف",
                "delete": "مسح", "send": "إرسال", "send_message": "إرسال",
                "call": "مكالمة"}


class ConfirmDialog(QDialog):
    """The gate, in the light palette: ink title, brick consequence, real buttons."""

    def __init__(self, category: str, label: str, word: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("تأكيد")
        self.setLayoutDirection(Qt.RightToLeft)
        self.setObjectName("gate")
        self.setStyleSheet(f"#gate{{background:{PAPER};}}")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)

        title = QLabel("الخطوة دي مش هينفع أرجّعها بعدين")
        title.setFont(f(16.0, 600))
        title.setStyleSheet(f"color:{INK};")
        lay.addWidget(title)

        what = QLabel(label)
        what.setFont(f(12.5))
        what.setStyleSheet(f"color:{INK};")
        what.setWordWrap(True)
        lay.addWidget(what)
        self.what = what

        block = QFrame()
        block.setObjectName("consequence")
        block.setStyleSheet(
            f"#consequence{{background:{FAIL_TINT};border:1px solid #D7AC9E;"
            f"border-right:3px solid {FAIL};border-radius:6px;}}")
        bl = QVBoxLayout(block)
        bl.setContentsMargins(12, 9, 12, 10)
        kind = QLabel(f"النوع: {_CATEGORY_AR.get(category, category)}")
        kind.setFont(f(11.5, 600))
        kind.setStyleSheet(f"color:{FAIL};")
        bl.addWidget(kind)
        lay.addWidget(block)

        row = QHBoxLayout()
        row.setSpacing(9)
        stop = QPushButton("لأ، وقّف")
        stop.setFont(f(12.5, 600))
        stop.setCursor(Qt.PointingHandCursor)
        stop.setStyleSheet(
            f"QPushButton{{background:{INK};color:{PAPER};border:none;border-radius:7px;"
            "padding:11px 26px;} QPushButton:hover{background:#1B1B17;}")
        stop.clicked.connect(self.reject)
        go = QPushButton("أيوة، اعملها")
        go.setFont(f(12.5, 600))
        go.setCursor(Qt.PointingHandCursor)
        go.setStyleSheet(
            f"QPushButton{{background:{FAIL};color:#FFF7F3;border:none;border-radius:7px;"
            "padding:11px 22px;} QPushButton:hover{background:#8F3225;}")
        go.clicked.connect(self.accept)
        row.addWidget(stop, 2)
        row.addWidget(go, 1)
        lay.addSpacing(2)
        lay.addLayout(row)


class MicDialog(QDialog):
    """Every microphone on this machine, with what each one is hearing right now.

    A dead default device is invisible until something measures the others: the meter can
    sit at -66 dB on a device that is not the one Windows records with. So this lists every
    input, opens each one, shows its live level, marks the one in use, and lets him pick.
    «جرّب المايك» records three seconds and plays them back, so he hears what the app hears.
    """

    def __init__(self, parent=None, chosen: int | None = None, on_pick=None):
        super().__init__(parent)
        self.setWindowTitle("المايك")
        self.setLayoutDirection(Qt.RightToLeft)
        self.setObjectName("mic")
        self.setStyleSheet(f"#mic{{background:{PAPER};}}")
        self.setMinimumWidth(560)
        self.on_pick = on_pick
        self.chosen = chosen
        self.rows: dict[int, dict] = {}
        self.levels: dict[int, float] = {}
        self.streams: list = []
        self.recorded: list = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(10)
        title = QLabel("اختار المايك")
        title.setFont(f(15.0, 600))
        title.setStyleSheet(f"color:{INK};")
        lay.addWidget(title)
        self.lead = QLabel("المستوى بيتحدّث وانت بتتكلم. اختار اللي بيسمعك أعلى.")
        self.lead.setFont(f(11.0))
        self.lead.setStyleSheet(f"color:{DIMMER};")
        lay.addWidget(self.lead)

        self.table = QFrame()
        self.table.setStyleSheet(f"#devices{{background:{SURFACE};border:1px solid {HAIR};"
                                  "border-radius:8px;}")
        self.table.setObjectName("devices")
        self.table_lay = QVBoxLayout(self.table)
        self.table_lay.setContentsMargins(12, 10, 12, 10)
        self.table_lay.setSpacing(7)
        lay.addWidget(self.table)

        self.note = QLabel("")
        self.note.setFont(f(11.0))
        self.note.setStyleSheet(f"color:{FAIL};")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)

        row = QHBoxLayout()
        row.setSpacing(9)
        self.try_btn = QPushButton("جرّب المايك")
        self.try_btn.setFont(f(12.0, 600))
        self.try_btn.setCursor(Qt.PointingHandCursor)
        self.try_btn.setStyleSheet(
            f"QPushButton{{background:{DEEP};color:{PAPER};border:none;border-radius:7px;"
            "padding:10px 20px;}")
        self.try_btn.clicked.connect(self.try_mic)
        row.addWidget(self.try_btn)
        row.addStretch(1)
        close = QPushButton("تمام")
        close.setFont(f(12.0, 600))
        close.setCursor(Qt.PointingHandCursor)
        close.setStyleSheet(
            f"QPushButton{{background:{INK};color:{PAPER};border:none;border-radius:7px;"
            "padding:10px 22px;}")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

        self._build_rows()
        self._open_streams()
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    # ---- the list
    def _build_rows(self) -> None:
        from . import live as live_mod

        while self.table_lay.count():
            item = self.table_lay.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for dev in live_mod.input_devices():
            line = QWidget()
            hl = QHBoxLayout(line)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(9)
            pick = QPushButton()
            pick.setFixedSize(22, 22)
            pick.setCursor(Qt.PointingHandCursor)
            picked = self.chosen == dev["index"] or (self.chosen is None and dev["default"])
            pick.setStyleSheet(
                f"QPushButton{{border:1px solid {HAIR_STRONG};border-radius:11px;"
                f"background:{DEEP if picked else 'transparent'};}}")
            pick.clicked.connect(lambda _=False, i=dev["index"], n=dev["name"]: self.pick(i, n))
            hl.addWidget(pick)
            name = QLabel(dev["name"])
            name.setFont(f(11.5))
            name.setStyleSheet(f"color:{INK};")
            hl.addWidget(name, 1)
            level = QLabel("[....................] -120 dB")
            level.setFont(f(10.5))
            level.setStyleSheet(f"color:{DIMMER};")
            hl.addWidget(level)
            self.table_lay.addWidget(line)
            self.rows[dev["index"]] = {"pick": pick, "level": level, "name": dev["name"]}

    def pick(self, index: int, name: str) -> None:
        from . import live as live_mod

        self.chosen = index
        live_mod.save_device(index, name)
        for i, row in self.rows.items():
            row["pick"].setStyleSheet(
                f"QPushButton{{border:1px solid {HAIR_STRONG};border-radius:11px;"
                f"background:{DEEP if i == index else 'transparent'};}}")
        self.note.setText(f"المايك المختار: {name}")
        if callable(self.on_pick):
            self.on_pick(index, name)

    # ---- live levels
    def _open_streams(self) -> None:
        from . import live as live_mod

        try:
            import sounddevice as sd
        except Exception:                                # noqa: BLE001
            self.note.setText("مقدرتش أفتح المايك على الجهاز ده.")
            return
        for index in list(self.rows):
            rate = live_mod.pick_rate(sd, index)
            if rate is None:
                self.rows[index]["level"].setText("مش بيقبل تسجيل")
                continue

            def make(index=index):
                def cb(indata, _frames, _t, _status):     # noqa: ANN001
                    try:
                        block = np.asarray(indata, dtype=np.float32).reshape(-1)
                        peak = float(np.abs(block).max()) if block.size else 0.0
                        db = 20.0 * float(np.log10(peak)) if peak > 0 else -120.0
                        self.levels[index] = max(db, self.levels.get(index, -120.0))
                    except Exception:                    # noqa: BLE001
                        pass
                return cb

            try:
                stream = sd.InputStream(samplerate=rate, channels=1, dtype="float32",
                                        blocksize=0, device=index, callback=make())
                stream.start()
                self.streams.append(stream)
            except Exception:                            # noqa: BLE001
                self.rows[index]["level"].setText("مقفول")

    def _tick(self) -> None:
        for index, row in self.rows.items():
            if index not in self.levels:
                continue
            db = self.levels[index]
            bars = max(0, min(20, int((db + 60) / 3)))
            row["level"].setText(f"[{'#' * bars}{'.' * (20 - bars)}] {db:.0f} dB")
            # decay, so the number is what he is saying now and not the loudest ever
            self.levels[index] = max(-120.0, db - 6.0)
        chosen = self.chosen if self.chosen is not None else next(
            (i for i, r in self.rows.items()), None)
        if chosen is not None and self.levels.get(chosen, -120.0) <= -95.0:
            name = self.rows.get(chosen, {}).get("name", "")
            self.note.setText(f"المايك ده مش بيوصل منه صوت دلوقتي: {name}")

    def try_mic(self) -> None:
        """Three seconds from the chosen device, then the same audio back through the speakers."""
        from . import live as live_mod

        index = self.chosen
        if index is None and self.rows:
            index = next(iter(self.rows))
        self.try_btn.setEnabled(False)
        self.try_btn.setText("بسجّل ٣ ثواني…")
        QApplication.processEvents()
        try:
            import sounddevice as sd
            rate = live_mod.pick_rate(sd, index)
            if rate is None:
                self.note.setText("المايك ده مش بيقبل تسجيل.")
                return
            data = sd.rec(int(rate * 3.0), samplerate=rate, channels=1,
                          dtype="float32", device=index)
            sd.wait()
            audio = live_mod.resample(np.asarray(data, dtype=np.float32).reshape(-1), rate)
            peak = float(np.abs(audio).max()) if audio.size else 0.0
            before = round(20.0 * float(np.log10(peak)), 1) if peak > 0 else -120.0
            lifted = live_mod.normalise(audio)
            after = round(20.0 * float(np.log10(max(1e-9, float(np.abs(lifted).max())))), 1)
            self.note.setText(f"المستوى: {before:.0f} dB، بعد التكبير {after:.0f} dB. "
                              "دلوقتي هتسمع اللي سمعته.")
            QApplication.processEvents()
            sd.play(lifted, rate)
            sd.wait()
            self.note.setText(self.note.text() + " خلص.")
        except Exception as exc:                         # noqa: BLE001
            self.note.setText(f"مقدرتش أسجل أو أشغّل: {type(exc).__name__}")
        finally:
            self.try_btn.setEnabled(True)
            self.try_btn.setText("جرّب المايك")

    def closeEvent(self, event):                          # noqa: N802
        self._stop_streams()
        super().closeEvent(event)

    def accept(self):
        self._stop_streams()
        super().accept()

    def _stop_streams(self) -> None:
        if getattr(self, "timer", None) is not None:
            self.timer.stop()
        for stream in self.streams:
            try:
                stream.stop()
                stream.close()
            except Exception:                            # noqa: BLE001
                pass
        self.streams = []


class WhichDialog(QDialog):
    """A question with two answers: both are buttons, and both can be said.

    The recogniser cannot tell «افتح» from «اقفل» in his own recordings, so an open that
    has a close twin is asked about instead of guessed at. That question used to be a line
    of text with nothing to answer it with. Now it is a question he can answer by hand or
    by voice, and it is still the case that nothing runs until he answers.
    """

    def __init__(self, options, question: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("سؤال")
        self.setLayoutDirection(Qt.RightToLeft)
        self.setObjectName("which")
        self.setStyleSheet(f"#which{{background:{PAPER};}}")
        self.setMinimumWidth(460)
        self.chosen = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)

        title = QLabel("سمعتك، بس مش متأكد")
        title.setFont(f(16.0, 600))
        title.setStyleSheet(f"color:{INK};")
        lay.addWidget(title)

        what = QLabel(question or "أعمل إيه؟")
        what.setFont(f(12.5))
        what.setStyleSheet(f"color:{INK};")
        what.setWordWrap(True)
        lay.addWidget(what)
        self.what = what

        # the whole phrase, because a bare verb is refused: telling him to say «افتح»
        # when only «افتح المفكرة» can be accepted would be a question he cannot answer
        hint = QLabel("تقدر تقول: «%s» ولا «%s»" % tuple(str(o) for o in list(options)[:2]))
        hint.setFont(f(10.5))
        hint.setStyleSheet(f"color:{DIMMER};")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.hint = hint

        row = QHBoxLayout()
        row.setSpacing(9)
        for i, option in enumerate(list(options)[:2]):
            b = QPushButton(str(option))
            b.setFont(f(12.5, 600))
            b.setCursor(Qt.PointingHandCursor)
            style = (f"QPushButton{{background:{INK};color:{PAPER};border:none;"
                     "border-radius:7px;padding:11px 22px;} QPushButton:hover{background:#1B1B17;}")
            if i:
                style = (f"QPushButton{{background:{SURFACE};color:{INK};border:1px solid {HAIR_STRONG};"
                         "border-radius:7px;padding:11px 22px;} QPushButton:hover{border-color:%s;}" % INK)
            b.setStyleSheet(style)
            b.clicked.connect(lambda _=False, o=str(option): self.pick_text(o))
            row.addWidget(b, 1)
        lay.addSpacing(2)
        lay.addLayout(row)

    def pick_text(self, option: str):
        self.chosen = option
        self.accept()

    def pick(self, index: int):
        buttons = [b for b in self.findChildren(QPushButton)]
        if 0 <= index < len(buttons):
            self.pick_text(buttons[index].text())



_SPEAKER = {"made": False, "speaker": None}


def _slots_of(action) -> dict:
    """The slots of an action, whatever shape the decoder handed back.

    The wheel has answered in three shapes: a dict, a list of (name, value) pairs, and a
    flat ('send_message', 'contact', 'ساره') tuple. The last one used to raise
    ValueError: dictionary update sequence element #0 has length 7, inside the slot that
    answers the microphone, which aborted the whole window update and left the question
    never asked. A window that cannot read the slots must still ask.
    """
    if not isinstance(action, (tuple, list)) or len(action) < 2:
        return {}
    rest = action[1:]
    if len(rest) == 1:
        rest = rest[0]
    if isinstance(rest, dict):
        return dict(rest)
    if isinstance(rest, str):
        return {}
    if isinstance(rest, (tuple, list)):
        pairs = [x for x in rest if isinstance(x, (tuple, list)) and len(x) == 2]
        if len(pairs) == len(rest) and pairs:
            return {str(k): v for k, v in pairs}
        if len(rest) == 2 and isinstance(rest[0], str):
            return {str(rest[0]): rest[1]}
    return {}


def _build_speaker():
    """The one voice out this process speaks through, or None if the module is absent.

    One per process, not one per window: opening SAPI is not free, and a proof that builds
    a window per segment opened it eleven times and stalled on the seventh. A window that
    never asks anything never touches it.
    """
    if _SPEAKER["made"]:
        return _SPEAKER["speaker"]
    _SPEAKER["made"] = True
    try:
        from .voice import Speaker

        _SPEAKER["speaker"] = Speaker()
    except Exception:                                   # noqa: BLE001
        _SPEAKER["speaker"] = None
    return _SPEAKER["speaker"]


def _speech_ok(speaker) -> bool:
    """Whether this machine can actually speak, asked once per process."""
    if speaker is None:
        return False
    if _SPEAKER.get("ok") is not None:
        return bool(_SPEAKER["ok"])
    try:
        _SPEAKER["ok"] = bool(speaker.available)
    except Exception:                                   # noqa: BLE001
        _SPEAKER["ok"] = False
    return bool(_SPEAKER["ok"])


# ------------------------------------------------------------------ the window

def _has_arabic(text: str) -> bool:
    """True when a transcript holds Arabic letters. "III" is not something he said."""
    return any("\u0600" <= ch <= "\u06ff" for ch in str(text or ""))


class Window(QWidget):
    # the voice worker runs off the main thread, so it reports back with a signal: a
    # QTimer made inside that thread has no event loop to fire in, which is exactly how
    # the first proof on the runner ended with the ring still listening and nothing run
    voice_ready = Signal(object)
    # a sentence the live microphone finished, on its own thread: the same handler as one
    # press, except that the microphone stays open afterwards
    live_ready = Signal(object)

    def __init__(self, engine, status: dict, source=None, recogniser=None,
                 speaker=None):
        super().__init__()
        # the recogniser is built once and stays: whisper encodes a fixed thirty-second
        # window, and paying a model load on top of it on every press is the difference
        # between an assistant and a form
        self._recogniser = recogniser
        self.engine = engine
        self.status = dict(status or {})
        # where the microphone's audio comes from: the default input when shipped, a
        # wav when something is proving the path on a machine with no microphone
        self.source = source
        self._voice_thread = None
        self.rows: dict[int, StepRow] = {}
        self.worker = None
        self.thread = None
        self.busy = False
        self._shots_dir = ""
        self._shot_after_finish = None

        # the voice out: one Speaker for the whole window, and every line it says is
        # kept so a proof can read back what was spoken, in order, with its times
        self.speaker = speaker if speaker is not None else _build_speaker()
        self.spoken: list = []
        # asked once per process, whatever the number of windows: the first window pays
        # for the probe, the rest read the answer, and a machine with no Arabic voice is
        # told once instead of eleven times
        self.speech_ok = _speech_ok(self.speaker)
        # the room has to go quiet between a spoken line and the microphone opening:
        # the speaker and the microphone share it, and an app that hears itself say
        # «أيوة» answers its own question
        self.SPEAK_SETTLE = 0.35
        self.SPEAK_DEADLINE = 8.0

        # the engine's safety question is asked in this window and nowhere else
        self.confirmer = Confirmer(self)
        try:
            self.engine.confirm = self.confirmer
        except Exception:
            pass

        self.voice_ready.connect(self._after_listen, Qt.QueuedConnection)
        self.live_ready.connect(self._after_live, Qt.QueuedConnection)
        self.live = None

        self.setWindowTitle("Nyxel")
        self.setLayoutDirection(Qt.RightToLeft)
        self.resize(1000, 820)
        self.setMinimumSize(860, 640)
        # scoped to this widget: a bare rule would paint paper behind every label
        # inside a tinted card and hide the tint
        self.setObjectName("root")
        self.setStyleSheet(f"#root{{background:{PAPER};}}")

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 22, 30, 18)
        root.setSpacing(0)

        # --- header
        head = QHBoxLayout()
        head.setSpacing(12)
        self.mark = Wordmark(18, self)
        head.addWidget(self.mark, 0, Qt.AlignVCenter)
        head.addWidget(Hairline(vertical=True, length=15))
        sub = QLabel("مساعد بيشتغل على جهازك")
        sub.setFont(f(11.5))
        sub.setStyleSheet(f"color:{DIMMER};")
        head.addWidget(sub, 0, Qt.AlignVCenter)
        head.addStretch(1)
        root.addLayout(head)

        root.addSpacing(26)

        # --- the button and what it is doing
        centre = QVBoxLayout()
        centre.setSpacing(0)
        self.mic = MicButton(self._mic_state(), self)
        self.mic.clicked.connect(self.on_mic)
        centre.addWidget(self.mic, 0, Qt.AlignHCenter)
        centre.addSpacing(12)
        self.mic_label = QLabel("")
        self.mic_label.setFont(f(14.5, 600))
        self.mic_label.setAlignment(Qt.AlignHCenter)
        self.mic_label.setStyleSheet(f"color:{INK};")
        centre.addWidget(self.mic_label)
        centre.addSpacing(3)
        self.mic_note = QLabel("")
        self.mic_note.setFont(f(10.5))
        self.mic_note.setAlignment(Qt.AlignHCenter)
        self.mic_note.setWordWrap(True)
        self.mic_note.setStyleSheet(f"color:{DIMMER};")
        centre.addWidget(self.mic_note)
        centre.addSpacing(14)
        self.invite = QPushButton("سجّل صوتك")
        self.invite.setFont(f(12.0, 600))
        self.invite.setCursor(Qt.PointingHandCursor)
        self.invite.setMinimumHeight(36)
        self.invite.setStyleSheet(
            f"QPushButton{{background:transparent;color:{INK};"
            f"border:1px solid {HAIR_STRONG};border-radius:8px;padding:0 18px;}}"
            f"QPushButton:hover{{border-color:{INK};}}")
        # nothing reaches enrolment from here any more. The widget stays, disabled and
        # hidden, so the layout the pictures compare against does not move.
        self.invite.hide()
        self.invite.setEnabled(False)
        centre.addWidget(self.invite, 0, Qt.AlignHCenter)
        root.addLayout(centre)

        root.addSpacing(20)

        # --- typed orders: always here, never a fallback
        self.input_card = QFrame()
        self.input_card.setObjectName("input")
        self.input_card.setStyleSheet(
            f"#input{{background:{SURFACE};border:1px solid {HAIR};border-radius:11px;}}")
        il = QHBoxLayout(self.input_card)
        il.setContentsMargins(8, 7, 14, 7)
        il.setSpacing(8)
        self.run_btn = QPushButton("نفّذ")
        self.run_btn.setFont(f(12.5, 600))
        self.run_btn.setCursor(Qt.PointingHandCursor)
        self.run_btn.setFixedSize(78, 38)
        self.run_btn.setStyleSheet(
            f"QPushButton{{background:{INK};color:{PAPER};border:none;border-radius:8px;}}"
            "QPushButton:hover{background:#1B1B17;}"
            f"QPushButton:disabled{{background:{HAIR};color:{DIMMER};}}")
        self.run_btn.clicked.connect(self.submit)
        il.addWidget(self.run_btn)
        self.field = QLineEdit()
        self.field.setFont(f(14.5))
        self.field.setPlaceholderText("اكتب أمرك بالعربي… مثال: افتح المفكرة")
        self.field.setStyleSheet(
            f"QLineEdit{{background:transparent;border:none;color:{INK};padding:6px 2px;}}"
            f"QLineEdit::placeholder{{color:{DIMMER};}}")
        self.field.setLayoutDirection(Qt.RightToLeft)
        self.field.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.field.returnPressed.connect(self.submit)
        il.addWidget(self.field, 1)
        root.addWidget(self.input_card)

        root.addSpacing(7)
        self.hint = QLabel("دوس على المايك واتكلم، أو اكتب تحت.")
        self.hint.setFont(f(10.0))
        self.hint.setStyleSheet(f"color:{DIMMER};")
        self.hint.setAlignment(Qt.AlignRight)
        root.addWidget(self.hint)

        # what this machine cannot do belongs next to the field, not in the footer:
        # he reads it in the same place he is about to type
        self.mic_btn = QPushButton("اختار المايك")
        self.mic_btn.setFont(f(10.0))
        self.mic_btn.setCursor(Qt.PointingHandCursor)
        self.mic_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{DEEP};border:1px solid {HAIR_STRONG};"
            "border-radius:6px;padding:4px 10px;}")
        self.mic_btn.clicked.connect(self.open_mic_dialog)
        self.mic_btn.hide()
        root.addWidget(self.mic_btn, 0, Qt.AlignRight)

        self.device_line = QLabel("")
        self.device_line.setFont(f(10.0))
        self.device_line.setStyleSheet(f"color:{DIMMER};")
        self.device_line.setAlignment(Qt.AlignRight)
        self.device_line.hide()
        root.addWidget(self.device_line)

        # what the stream actually opened, and where the last five seconds were written:
        # the two things that end the guessing when a microphone is quiet
        self.stream_line = QLabel("")
        self.stream_line.setFont(f(9.5))
        self.stream_line.setStyleSheet(f"color:{DIMMER};")
        self.stream_line.setAlignment(Qt.AlignRight)
        self.stream_line.setWordWrap(True)
        self.stream_line.hide()
        root.addWidget(self.stream_line)

        self.signal_line = QLabel("")
        self.signal_line.setFont(f(10.5))
        self.signal_line.setStyleSheet(f"color:{FAIL};")
        self.signal_line.setAlignment(Qt.AlignRight)
        self.signal_line.setWordWrap(True)
        self.signal_line.hide()
        root.addWidget(self.signal_line)

        self.heard_line = QLabel("")
        self.heard_line.setFont(f(12.5))
        self.heard_line.setStyleSheet(f"color:{INK};")
        self.heard_line.setAlignment(Qt.AlignRight)
        self.heard_line.setWordWrap(True)
        root.addWidget(self.heard_line)

        self.model_line = QLabel("")
        self.model_line.setFont(f(10.5))
        self.model_line.setStyleSheet(f"color:{WAIT};")
        self.model_line.setAlignment(Qt.AlignRight)
        self.model_line.setWordWrap(True)
        root.addSpacing(6)
        root.addWidget(self.model_line)

        root.addSpacing(10)

        # --- the steps
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollBar:vertical{background:transparent;width:7px;margin:0;}"
            f"QScrollBar::handle:vertical{{background:{HAIR_STRONG};border-radius:3px;"
            "min-height:36px;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}")
        self.scroll.viewport().setStyleSheet("background:transparent;")
        self.holder = QWidget()
        self.holder.setStyleSheet("background:transparent;")
        self.steps = QVBoxLayout(self.holder)
        self.steps.setContentsMargins(0, 2, 0, 2)
        self.steps.setSpacing(8)
        self.steps.addStretch(1)
        self.scroll.setWidget(self.holder)
        root.addWidget(self.scroll, 1)

        # the enrolment screen takes this place, in this same window, when he asks for it
        self.enrol_holder = QWidget()
        self.enrol_holder.setStyleSheet("background:transparent;")
        self.enrol_layout = QVBoxLayout(self.enrol_holder)
        self.enrol_layout.setContentsMargins(0, 0, 0, 0)
        self.enrol_holder.hide()
        root.addWidget(self.enrol_holder, 1)

        self.empty = QLabel("لسه مفيش حاجة اتعملت.\nاكتب أمرك فوق، والخطوات هتظهر هنا واحدة واحدة.")
        self.empty.setFont(f(12.0))
        self.empty.setStyleSheet(f"color:{DIMMER};")
        self.empty.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        self.steps.insertSpacing(0, 26)
        self.steps.insertWidget(1, self.empty, 0, Qt.AlignHCenter | Qt.AlignTop)

        root.addSpacing(12)

        # --- the quiet line
        foot = QHBoxLayout()
        foot.setSpacing(10)
        offline = QLabel("بيشتغل على الجهاز ده لوحده، من غير إنترنت.")
        offline.setFont(f(10.5))
        offline.setStyleSheet(f"color:{DIM};")
        foot.addWidget(offline)
        foot.addStretch(1)
        root.addLayout(foot)

        self._apply_status()

    # ---------------------------------------------------------------- status
    def _mic_state(self) -> str:
        # the rule lives in the engine, where it is tested without a window; imported
        # here rather than at the top so this module still stands on its own
        from .ui_engine import mic_state
        return mic_state(getattr(self, "status", {}) or {})

    def _apply_status(self):
        st = self.status
        state = self._mic_state()
        self.mic.set_state(state)
        if state == "working":
            self.mic_label.setText("اضغط واتكلم")
            self.mic_note.setText("بيسمع من الميكروفون وبيحوّل كلامك لنص على الجهاز.")
        else:
            self.mic_label.setText("الصوت مش متاح على الجهاز ده")
            self.mic_note.setText(_why_arabic(st))
            self.mic_note.setToolTip(" | ".join(
                x for x in (st.get("mic_why"), st.get("voice_why")) if x))
        # enrolment is not on his path: the microphone works without it, so the
        # invitation is never shown and nothing asks him to record
        self.invite.setVisible(False)
        lines = []
        if not st.get("model"):
            lines.append("الموديل مش متسطّب: الأوامر المباشرة شغالة، والباقي محتاج الموديل.")
        try:
            from .ui_engine import listening_line
            lines.append(listening_line())
        except Exception:                                # noqa: BLE001
            pass
        try:
            mic_why = str(st.get("mic_why") or "")
            if mic_why:
                lines.append(f"المايك: {mic_why}")
        except Exception:                                # noqa: BLE001
            pass
        if self.speech_ok is None:
            self.speech_ok = _speech_ok(self.speaker)
        if not self.speech_ok:
            # said once, where he is about to type, in his language: without an Arabic
            # voice the app asks on screen and stays silent, and that must not look like
            # a fault in the program
            lines.append("مفيش صوت عربي في ويندوز، فالبرنامج هيسألك على الشاشة بس. "
                         "الإعدادات > الوقت واللغة > الكلام > إضافة أصوات > العربية (مصر).")
        self.model_line.setText("\n".join(lines))
        self.model_line.setVisible(bool(lines))

    # ------------------------------------------------------------ enrolment
    def open_enrolment(self):
        """The way out sits under the microphone, where the limitation is."""
        from . import enrol
        self.enrol_screen = enrol.start_screen(self)
        self.enrol_screen.finished.connect(self.close_enrolment)
        self.enrol_layout.addWidget(self.enrol_screen)
        for w in (self.mic, self.mic_label, self.mic_note, self.invite,
                  self.input_card, self.hint, self.model_line, self.scroll):
            w.hide()
        self.enrol_holder.show()

    def close_enrolment(self, enrolled=False):
        for w in (self.mic, self.mic_label, self.mic_note, self.input_card,
                  self.hint, self.model_line, self.scroll):
            w.show()
        self.enrol_holder.hide()
        if getattr(self, "enrol_screen", None) is not None:
            self.enrol_screen.setParent(None)
            self.enrol_screen.deleteLater()
            self.enrol_screen = None
        if enrolled:
            self.status["enrolled"] = True
        self._apply_status()

    # ---------------------------------------------------------------- actions
    def on_mic(self):
        # the microphone listens on the first press, on a machine that has never recorded
        # anything: enrolment is not on this path, and he said no to it in as many words.
        # Pressing it again closes it, because it stays open now.
        if self.busy:
            return
        if getattr(self, "live", None) is not None:
            self.stop_live()
            return
        if self._mic_state() != "working":
            # nothing is listening, so nothing may look like it is
            return
        self.start_live()

    # ------------------------------------------------------------- the voice
    def start_live(self):
        """One press: the microphone stays open, and silence ends each sentence.

        The recording is not a fixed length any more. Silero VAD, which ships inside the
        recogniser, says where the speech is, and the utterance is cut about half a second
        after he stops. Nothing is sent until a sentence is finished.
        """
        from . import live as live_mod

        if self._recogniser is None:
            from . import ui_engine
            self._recogniser = ui_engine.client_recogniser()
        self.mic.set_listening(True)
        self.mic_label.setText("بسمعك على طول")
        self.mic_note.setText("اتكلم عادي. لما تسكت هينفّذ، أو يسألك. دوس تاني تقفل.")
        device = live_mod.saved_device()
        if device is None:
            # first press on this machine: measure every input and open the one with the
            # most signal. A dead default device is what made an hour of his time useless.
            self.mic_label.setText("بجرب المايكات…")
            self.mic_note.setText("ثانية واحدة، بشوف أي مايك بيسمعك.")
            QApplication.processEvents()
            try:
                rows = live_mod.probe_levels(0.6)
                device = live_mod.best_device(rows)
                name = next((r["name"] for r in rows if r["index"] == device), "")
                if device is not None:
                    live_mod.save_device(device, name)
            except Exception:                            # noqa: BLE001
                device = None
        try:
            self.live = live_mod.LiveStream(self._on_utterance, device=device).start()
            self.device_line.show()
            self.mic_btn.show()
            self._show_stream_info()
            self._start_meter()
        except Exception as exc:                        # noqa: BLE001
            # a fallback that records four seconds without saying so is how a broken
            # microphone looked like a broken program. So: if a clip was handed in (the
            # proofs, and the window proof on a runner with no sound card) it listens to
            # that clip and says so; otherwise it names the failure and stays off.
            self.live = None
            self.mic.set_listening(False)
            self.mic_label.setText("مقدرتش أفتح المايك")
            self.mic_note.setText(f"{type(exc).__name__}: {exc}")
            if getattr(self, "source", None) is not None:
                self.mic_label.setText("بسمع من ملف")
                self.mic_note.setText("مفيش مايك على الجهاز ده، فبسمع الملف اللي اتحطلي.")
                self.start_listening()

    def open_mic_dialog(self):
        """Every microphone, its live level, and a recording he can hear back."""
        was_live = getattr(self, "live", None) is not None
        if was_live:
            self.stop_live()
        from . import live as live_mod
        dlg = MicDialog(self, chosen=live_mod.saved_device(), on_pick=self._picked_mic)
        self.mic_dialog = dlg
        dlg.exec()
        self.mic_dialog = None
        if was_live:
            self.start_live()

    def _picked_mic(self, index: int, name: str):
        self.device_line.setText(f"المايك: {name}")
        self.device_line.show()

    def _show_stream_info(self):
        """Device, rate, channels, block size and format, once, as the stream opened."""
        stream = getattr(self, "live", None)
        if stream is None:
            return
        info = (stream.health() or {}).get("opened_with") or {}
        if not info:
            return
        self.stream_line.setText(
            f"فتحت: {info.get('device')} · {info.get('samplerate')} Hz · "
            f"{info.get('channels')} قناة · {info.get('dtype')} · "
            f"بلوك {info.get('blocksize')} · "
            + ("محوّل لـ 16000" if info.get("resampled") else "من غير تحويل"))
        self.stream_line.show()

    def _start_meter(self):
        """Show the level the microphone is actually delivering, ten times a second.

        Without it a dead device and a quiet room look the same, and he is left debugging
        the recogniser when the problem is that no sound is arriving at all.
        """
        if getattr(self, "meter", None) is None:
            self.meter = QTimer(self)
            self.meter.setInterval(100)
            self.meter.timeout.connect(self._tick_meter)
        self.meter.start()

    def _tick_meter(self):
        stream = getattr(self, "live", None)
        if stream is None:
            if getattr(self, "meter", None) is not None:
                self.meter.stop()
            return
        health = stream.health()
        level = float(health.get("level_dbfs", -120.0))
        bars = max(0, min(20, int((level + 60) / 3)))
        # the number is what the device delivers, before the gain: a quiet microphone has
        # to look quiet, otherwise the lift hides a device that is barely hearing him
        self.device_line.setText(
            f"المايك: {health.get('device') or 'الافتراضي'}   "
            f"[{'#' * bars}{'.' * (20 - bars)}] {level:.0f} dB قبل التكبير")
        # every second, keep the last five seconds of the raw stream on disk and show
        # where: if the words are wrong, this file says whether the audio was ever there
        self._wav_ticks = int(getattr(self, "_wav_ticks", 0)) + 1
        if self._wav_ticks % 10 == 0:
            path = stream.snapshot_wav()
            if path:
                self.stream_line.setText(
                    (self.stream_line.text().split(" · آخر ٥ ثواني")[0])
                    + f" · آخر ٥ ثواني: {path}")
                self.stream_line.show()
        problem = health.get("problem") or ""
        self.mic.set_level(level)
        if problem:
            # the capture fault has its own line: the note under the microphone belongs to
            # the last thing it heard, and a meter that overwrites it erases the answer
            self.signal_line.setText(problem)
            self.signal_line.show()
            self.mic_label.setText("مفيش صوت واصل")
        else:
            self.signal_line.hide()
            self.mic_label.setText("بسمعك على طول")

    def stop_live(self):
        stream = getattr(self, "live", None)
        if getattr(self, "meter", None) is not None:
            self.meter.stop()
        self.device_line.hide()
        self.stream_line.hide()
        self.mic_btn.hide()
        self.signal_line.hide()
        self.live = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:                            # noqa: BLE001
                pass
        self.mic.set_listening(False)
        self._apply_status()

    def _on_utterance(self, utterance):
        """Called on the audio thread for every finished sentence."""
        from . import live as live_mod, ui_engine

        if self.busy:
            # a step is running: talking over it would start a second one
            return
        path = ""
        try:
            out = os.path.join(tempfile.gettempdir(), "nyxel-live")
            os.makedirs(out, exist_ok=True)
            path = live_mod.write_wav(
                live_mod.normalise(utterance.audio),
                os.path.join(out, "utt-%s.wav" % time.strftime("%H%M%S") + "-%d.wav" % id(utterance)))
            got = ui_engine.hear_utterance(path, self.status, recogniser=self._recogniser)
        except Exception as exc:                          # noqa: BLE001
            got = {"ok": False, "why": f"{type(exc).__name__}: {exc}", "heard": None}
        got["live"] = True
        got["endpoint_delay"] = utterance.endpoint_delay
        got["level_dbfs"] = utterance.level_dbfs
        self.live_ready.emit(got)

    def _after_live(self, got: dict):
        self._after_listen(got, live=True)

    def start_listening(self):
        """Record one clip off the main thread, then act on what the client heard."""
        self.mic.set_listening(True)
        self.mic_label.setText("بسمعك…")
        self.mic_note.setText("اتكلم عادي. لما تخلص هأنفّذ، أو أسألك لو مش متأكد.")
        self._voice_thread = threading.Thread(target=self._listen_worker, daemon=True)
        self._voice_thread.start()

    def _listen_worker(self):
        from . import ui_engine

        try:
            if self._recogniser is None:
                self._recogniser = ui_engine.client_recogniser()
            got = ui_engine.listen_once(self.status, source=self.source,
                                        recogniser=self._recogniser)
        except Exception as exc:                        # noqa: BLE001
            got = {"ok": False, "why": f"{type(exc).__name__}: {exc}", "heard": None}
        self.voice_ready.emit(got)

    def _after_listen(self, got: dict, live: bool = False):
        from . import ui_engine

        # what it heard, on screen, whatever happens next: without this he and I are both
        # guessing at what reached the recogniser
        heard_obj = (got or {}).get("heard")
        raw = getattr(heard_obj, "raw", None) or {}
        words = str(getattr(heard_obj, "text", "") or "").strip()
        transcript = str(raw.get("transcript") or "").strip()
        engine = str((got or {}).get("engine") or "")
        secs = ((got or {}).get("seconds") or {})
        if words:
            self.heard_line.setText(f"سمعت ({engine or '؟'}): {words}")
        elif transcript and _has_arabic(transcript):
            # heard but not understood: he still gets to see every word that reached the
            # recogniser, so a miss is never a blank screen he cannot argue with
            self.heard_line.setText(f"اللي وصلني ({engine or '؟'}): {transcript}")
        elif (got or {}).get("ok") is False:
            self.heard_line.setText(f"مسمعتش حاجة ({engine or '؟'}): "
                                    f"{str((got or {}).get('why') or '')[:80]}")
        elif (got or {}).get("ok") is not False:
            self.heard_line.setText("مسمعتش حاجة")
        if secs:
            self.heard_line.setToolTip(" | ".join(f"{k}: {v}s" for k, v in secs.items()))
        if not live:
            self.mic.set_listening(False)
        # nothing that is not words gets as far as a question: «هه» and «III» are a
        # microphone that is not hearing him, not a sentence he has to answer for
        level = (got or {}).get("level_dbfs")
        junk = ""
        if (got or {}).get("ok"):
            junk = ui_engine.junk_reason(transcript or words, level)
        if junk:
            self.heard_line.setText("مسمعتش حاجة")
            self.mic_label.setText("مسمعتش حاجة")
            self.mic_note.setText(junk)
            if level is not None:
                self.signal_line.setText(
                    f"المستوى اللي وصلني: {float(level):.0f} dB قبل التكبير.")
                self.signal_line.show()
            return
        # the window knows one shape: what the recogniser heard. It never asks which
        # recogniser it was, and it never reads that engine's own report.
        heard = (got or {}).get("heard")
        said = ui_engine.spoken_command(heard)
        if not (got or {}).get("ok"):
            self.mic_label.setText("مقدرتش أسمعك")
            self.mic_note.setText(str((got or {}).get("why") or "حاول تاني."))
            return
        if ui_engine.window_must_ask(heard):
            # the ask lives here, in every mode and whatever the decoder called it. No
            # answer, no command: nothing is handed to the engine and nothing leaves.
            slots = _slots_of(getattr(heard, "action", None))
            asked = self.ask(ui_engine.kind_of(heard) or "send",
                             str(getattr(heard, "message", "")
                                 or f"أعمل {getattr(heard, 'text', '')}؟"),
                             str(slots.get("contact") or getattr(heard, "text", "")))
            if not asked:
                self.mic_label.setText("ملغي")
                self.mic_note.setText("مفيش موافقة، فمعملتهاش.")
                return
            self.mic_label.setText("تمام")
            self.mic_note.setText("الإرسال نفسه لسه مش متبني في النسخة دي، فمفيش حاجة اتبعتت.")
            return
        mirror = list((getattr(heard, "raw", None) or {}).get("mirror") or [])
        if not said and len(mirror) >= 2:
            # the verb was not in the audio: the same sentence the other way round is a
            # real possibility, so he is asked which he meant. Nothing runs until he
            # answers, and the answer he picks goes through the engine like any other
            # sentence, so a close still has to be confirmed afterwards.
            chosen = self.ask_which(mirror[:2], str(getattr(heard, "message", "") or ""))
            if not chosen:
                self.mic_label.setText("ملغي")
                self.mic_note.setText("مفيش اختيار، فمعملتش حاجة.")
                return
            self.mic_label.setText("سمعتك")
            self.mic_note.setText(chosen)
            self.start(chosen)
            return
        offer = str((got or {}).get("offer") or "").strip()
        if not said and offer:
            # it heard words but not an order it may act on. Asking him to say it again was
            # the thing he complained about, so show what it heard and let a yes decide.
            if self.ask("offer", f"أعمل {offer}؟", offer):
                self.mic_label.setText("تمام")
                self.mic_note.setText(offer)
                self.start(offer)
            else:
                self.mic_label.setText("ملغي")
                self.mic_note.setText("مفيش موافقة، فمعملتش حاجة.")
            return
        if not said:
            # Nothing resolved. He must never be asked to say it again: he did say it, the
            # program did not understand. So the words it did hear are put back to him as
            # the action, and a yes runs them through the engine like any typed sentence.
            if transcript and _has_arabic(transcript):
                self.mic_label.setText("مفهمتش")
                self.mic_note.setText(f"مفهمتش «{transcript}». أعمله؟")
                if self.ask("offer", f"أعمله؟", transcript):
                    self.mic_label.setText("تمام")
                    self.mic_note.setText(transcript)
                    self.start(transcript)
                else:
                    self.mic_label.setText("ملغي")
                    self.mic_note.setText("مفيش موافقة، فمعملتش حاجة.")
                return
            # nothing at all reached the recogniser: that is a capture fault, and it is
            # said as one instead of blaming what he said
            stream = getattr(self, "live", None)
            why = (str((got or {}).get("why") or "")
                   or (stream.health().get("problem") if stream is not None else "") or "")
            self.mic_label.setText("مسمعتش حاجة")
            self.mic_note.setText(why or "مفيش كلام وصلني. اتكلم أقرب للمايك أو جرّب تاني.")
            self._say("مسمعتش حاجة")
            return
        self.mic_label.setText("سمعتك")
        self.mic_note.setText(str(getattr(heard, "confirm", "") or getattr(heard, "message", "") or said))
        # the sentence goes through the engine exactly as if it had been typed, so the
        # same gates apply: closing asks, locking asks, writing asks
        self.start(said)

    def submit(self):
        task = self.field.text().strip()
        if not task or self.busy:
            return
        self.field.clear()
        self.start(task)

    def start(self, task: str):
        self.busy = True
        self.run_btn.setEnabled(False)
        self.empty.hide()
        self.add_command(task)
        self.worker = _Worker(self.engine, task)   # no parent: it is moved to another thread
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.go)
        self.worker.event.connect(self.on_event)
        self.worker.finished.connect(self.on_finished)
        self.thread.start()

    def add_command(self, task: str):
        line = CommandLine(self)
        line.set_text(task)
        self.steps.insertWidget(self.steps.count() - 1, line)
        self._scroll_down()

    def on_event(self, ev: dict):
        kind = ev.get("kind")
        if kind == "plan":
            for s in ev.get("steps", []):
                row = StepRow(s.get("n", 0), s.get("text", ""), self)
                self.rows[s.get("n", 0)] = row
                row.set_running()
                self.steps.insertWidget(self.steps.count() - 1, row)
            self._scroll_down()
        elif kind == "step":
            n = ev.get("n", 0)
            row = self.rows.get(n)
            if row is None:
                row = StepRow(n, ev.get("caption", ""), self)
                self.rows[n] = row
                self.steps.insertWidget(self.steps.count() - 1, row)
            else:
                row.caption.setText(ev.get("caption", row.caption.text()))
            row.set_running()
            self._scroll_down()
        elif kind == "step_done":
            row = self.rows.get(ev.get("n", 0))
            if row is not None:
                row.set_done(True, ev.get("evidence", ()), ev.get("note", ""),
                             ev.get("verified"), ev.get("verified_note", ""),
                             caption=ev.get("caption", ""))
        elif kind == "step_failed":
            row = self.rows.get(ev.get("n", 0))
            if row is None:
                row = StepRow(ev.get("n", 0), ev.get("caption", ""), self)
                self.rows[ev.get("n", 0)] = row
                self.steps.insertWidget(self.steps.count() - 1, row)
            row.set_done(False, ev.get("evidence", ()), ev.get("reason", ""),
                         caption=ev.get("caption", ""), detail=ev.get("detail", ""))
        elif kind == "say":
            text = ev.get("text", "")
            if text:
                lab = QLabel(text)
                lab.setFont(f(11.0))
                lab.setStyleSheet(f"color:{DIM};")
                lab.setWordWrap(True)
                self.steps.insertWidget(self.steps.count() - 1, lab)
        self._scroll_down()

    def on_finished(self, result: dict):
        self.busy = False
        self.run_btn.setEnabled(True)
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait(2000)
        if self._shot_after_finish:
            fn, self._shot_after_finish = self._shot_after_finish, None
            QTimer.singleShot(260, fn)

    def _scroll_down(self):
        bar = self.scroll.verticalScrollBar()
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    # how long he has to answer by voice, and how many times the question is put to him.
    # The recording is capped by the source itself (four seconds for the microphone); this
    # is the outer deadline so a stuck decode cannot hold the window open.
    ANSWER_SECONDS = 4.0
    ANSWER_GRACE = 8.0
    ANSWER_TRIES = 2

    # On, because the answer now has to carry the word it confirms: a standalone «لا» is
    # heard as «أه» on this checkpoint, and a bare word can no longer confirm anything, so
    # the inversion cannot act. See docs/RESULTS-send-guard.md for the table.
    voice_answer = True

    # How long a question waits for an answer before it comes down. A question with no
    # answer and no deadline is a window that has stopped, and a stopped window reports
    # nothing at all. The buttons stay live for the whole time.
    answer_deadline = 60.0

    def submit(self):
        task = self.field.text().strip()
        if not task or self.busy:
            return
        self.field.clear()
        self.start(task)

    def start(self, task: str):
        self.busy = True
        self.run_btn.setEnabled(False)
        self.empty.hide()
        self.add_command(task)
        self.worker = _Worker(self.engine, task)   # no parent: it is moved to another thread
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.go)
        self.worker.event.connect(self.on_event)
        self.worker.finished.connect(self.on_finished)
        self.thread.start()

    def add_command(self, task: str):
        line = CommandLine(self)
        line.set_text(task)
        self.steps.insertWidget(self.steps.count() - 1, line)
        self._scroll_down()

    def on_event(self, ev: dict):
        kind = ev.get("kind")
        if kind == "plan":
            for s in ev.get("steps", []):
                row = StepRow(s.get("n", 0), s.get("text", ""), self)
                self.rows[s.get("n", 0)] = row
                row.set_running()
                self.steps.insertWidget(self.steps.count() - 1, row)
            self._scroll_down()
        elif kind == "step":
            n = ev.get("n", 0)
            row = self.rows.get(n)
            if row is None:
                row = StepRow(n, ev.get("caption", ""), self)
                self.rows[n] = row
                self.steps.insertWidget(self.steps.count() - 1, row)
            else:
                row.caption.setText(ev.get("caption", row.caption.text()))
            row.set_running()
            self._scroll_down()
        elif kind == "step_done":
            row = self.rows.get(ev.get("n", 0))
            if row is not None:
                row.set_done(True, ev.get("evidence", ()), ev.get("note", ""),
                             ev.get("verified"), ev.get("verified_note", ""),
                             caption=ev.get("caption", ""))
        elif kind == "step_failed":
            row = self.rows.get(ev.get("n", 0))
            if row is None:
                row = StepRow(ev.get("n", 0), ev.get("caption", ""), self)
                self.rows[ev.get("n", 0)] = row
                self.steps.insertWidget(self.steps.count() - 1, row)
            row.set_done(False, ev.get("evidence", ()), ev.get("reason", ""),
                         caption=ev.get("caption", ""), detail=ev.get("detail", ""))
        elif kind == "say":
            text = ev.get("text", "")
            if text:
                lab = QLabel(text)
                lab.setFont(f(11.0))
                lab.setStyleSheet(f"color:{DIM};")
                lab.setWordWrap(True)
                self.steps.insertWidget(self.steps.count() - 1, lab)
        self._scroll_down()

    def on_finished(self, result: dict):
        self.busy = False
        self.run_btn.setEnabled(True)
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait(2000)
        if self._shot_after_finish:
            fn, self._shot_after_finish = self._shot_after_finish, None
            QTimer.singleShot(260, fn)

    def _scroll_down(self):
        bar = self.scroll.verticalScrollBar()
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    # how long he has to answer by voice, and how many times the question is put to him.
    # The recording is capped by the source itself (four seconds for the microphone); this
    # is the outer deadline so a stuck decode cannot hold the window open.
    ANSWER_SECONDS = 4.0
    ANSWER_GRACE = 8.0
    ANSWER_TRIES = 2

    # On, because the answer now has to carry the word it confirms: a standalone «لا» is
    # heard as «أه» on this checkpoint, and a bare word can no longer confirm anything, so
    # the inversion cannot act. See docs/RESULTS-send-guard.md for the table.
    voice_answer = True

    # ---------------------------------------------------------------- voice out
    def _say(self, text: str) -> bool:
        """Say one line out loud, and finish before the microphone opens.

        Speech is synchronous on purpose. The listen that answers a question must start
        after the question's audio has left the speakers, or the microphone records the
        app and the answer becomes the app's own voice. A machine with no Arabic voice
        says nothing at all: it reports why, and the question is still asked on screen.
        """
        text = (text or "").strip()
        if not text or self.speaker is None:
            return False
        if not self.speech_ok:
            # nothing to speak with: the machine has no Arabic voice, and asking SAPI
            # anyway is how a window freezes on a machine with no audio output at all
            self.spoken.append({"text": text, "ok": False, "at": round(time.time(), 3),
                                "seconds": 0.0, "voice": None,
                                "why": getattr(self.speaker, "error", "") or "no Arabic voice"})
            return False
        started = time.time()
        ok = False
        err = ""
        # a spoken line must never hold the window: the engine is asked in a thread of its
        # own and given a deadline, so a hung SAPI costs the utterance and not the answer
        said = {}

        def speak():
            try:
                said["ok"] = bool(self.speaker.speak(text))
            except Exception as exc:                    # noqa: BLE001
                said["err"] = f"{type(exc).__name__}: {exc}"

        worker = threading.Thread(target=speak, daemon=True)
        worker.start()
        worker.join(self.SPEAK_DEADLINE)
        if worker.is_alive():
            err = "the voice did not finish in time"
        else:
            ok = bool(said.get("ok"))
            err = said.get("err", "")
        if err:
            try:
                self.speaker.error = err
            except Exception:                           # noqa: BLE001
                pass
        self.spoken.append({"text": text, "ok": ok,
                            "at": round(started, 3),
                            "seconds": round(time.time() - started, 3),
                            "voice": getattr(self.speaker, "voice_name", None),
                            "why": err})
        if ok:
            time.sleep(self.SPEAK_SETTLE)
        return ok

    @staticmethod
    def _nothing_done(reply: str) -> str:
        """The line he hears when a question ended without a yes. Nothing was run."""
        from . import answer as answer_mod

        if reply == "unclear":
            return "مش فاهم، فمعملتش حاجة."
        return answer_mod.sentence_for("silence")

    def ask(self, category: str, label: str, word: str) -> bool:
        """The guard, answered by voice or by the buttons, whichever he uses.

        The listen for the answer starts after the question is on screen and takes its own
        recording, never the audio the command came from, so a command can never confirm
        itself. Yes acts, no cancels, an unclear answer is asked again once, silence
        cancels, and the buttons stay live the whole time.
        """
        dlg = ConfirmDialog(category, label, word, self)
        # the question is spoken before the dialog is shown and before any listen opens:
        # hands-free means he hears what he is answering, not that he reads it
        self._say(label)
        # what the answer listen actually heard and what it decided, kept on the window so
        # a proof can report the question, the words, and the decision as one row. It is
        # evidence for the demo, not something the window reads back.
        self._note_answer({"kind": category, "target": "", "heard": [], "reply": ""})
        if not getattr(self, "voice_answer", True):
            # the buttons only, for a proof that wants to answer by hand, and still a
            # deadline: an unanswered question must not hold the window open for ever
            QTimer.singleShot(int(self.answer_deadline * 1000), dlg.reject)
            self.last_answer["reply"] = "button"
            return dlg.exec() == QDialog.Accepted
        state = {"reply": "", "tries": 0, "started": 0.0}
        # an absolute deadline: whatever the answer path is doing, this dialog comes down.
        # A window that waits forever on a listen reports nothing at all.
        hard_deadline = time.time() + max(self.answer_deadline,
                                          self.ANSWER_SECONDS + self.ANSWER_GRACE) + 20

        target = self._echo_target(category, label, word)
        self.last_answer["target"] = target

        def listen():
            state["reply"] = ""
            state["started"] = time.time()
            threading.Thread(target=self._answer_worker, args=(state, category, target),
                             daemon=True).start()

        def poll():
            reply = state["reply"]
            # the deadline is checked first, whatever the listen is doing: this check used
            # to sit below the error branch, so a microphone that kept failing kept the
            # question on screen for ever - 21 minutes on the silence clip of the voice
            # proof, which is how an abandoned window reports nothing at all.
            if time.time() > hard_deadline:
                timer.stop()
                dlg.reject()
                return
            if reply == "error":
                # the microphone, not he, failed. The question stays on screen with its
                # two buttons and waits for a click: a guard that vanishes when the audio
                # breaks is worse than one that never listened, because he cannot tell
                # whether the action happened. It is retried twice, then it closes.
                state["errors"] = int(state.get("errors") or 0) + 1
                if not state.get("told"):
                    state["told"] = True
                    try:
                        dlg.what.setText("مقدرتش أسمعك. دوس على زرار.")
                    except Exception:                   # noqa: BLE001
                        pass
                if state["errors"] >= 3:
                    timer.stop()
                    dlg.reject()
                return
            if reply == "yes":
                timer.stop()
                dlg.accept()
                return
            if reply in ("no", "silence"):
                timer.stop()
                dlg.reject()
                return
            if reply == "unclear":
                state["tries"] += 1
                if state["tries"] >= self.ANSWER_TRIES:
                    timer.stop()
                    dlg.reject()
                    return
                said = ""
                try:
                    said = self._echo_hint(category, target)
                    dlg.what.setText(said)
                except Exception:                       # noqa: BLE001
                    said = ""
                # the same words on the screen and in the air, then listen again
                self._say(said)
                listen()
                return
            if state["started"] and time.time() - state["started"] > self.ANSWER_SECONDS + self.ANSWER_GRACE:
                state["reply"] = "silence"

        timer = QTimer(self)
        timer.setInterval(120)
        timer.timeout.connect(poll)
        timer.start()
        listen()
        try:
            return dlg.exec() == QDialog.Accepted
        finally:
            timer.stop()
            self.last_answer["reply"] = state["reply"] or self.last_answer["reply"]
            if state["reply"] in ("silence", "unclear"):
                # he was asked and nothing came back: say so, because the screen may be
                # across the room and a silent window reads as a hang
                self._say(self._nothing_done(state["reply"]))

    def _note_answer(self, record: dict) -> dict:
        """Keep the question, the words, and the decision, in order, for the proof."""
        self.last_answer = record
        trail = getattr(self, "answer_trail", None)
        if trail is None:
            trail = self.answer_trail = []
        trail.append(record)
        return record

    def ask_which(self, options, question: str = "") -> str:
        """The two-way question, answered by hand or by voice. Empty means he did not pick.

        Same shape as the guard's ask: the listen starts after the question is on screen,
        an unclear answer is put to him once more in the form it needs, silence cancels,
        and the buttons stay live. It never chooses between the two by guessing.
        """
        options = [str(o) for o in list(options)[:2]]
        dlg = WhichDialog(options, question, self)
        # spoken before it is shown, for the same reason as the guard's question
        self._say(question or "أعمل إيه؟")
        record = self._note_answer({"kind": "which", "target": " / ".join(options),
                                    "heard": [], "reply": ""})
        if not getattr(self, "voice_answer", True):
            QTimer.singleShot(int(self.answer_deadline * 1000), dlg.reject)
            record["reply"] = "button"
            return dlg.chosen if dlg.exec() == QDialog.Accepted else ""
        state = {"reply": "", "tries": 0, "started": 0.0}
        hard_deadline = time.time() + max(self.answer_deadline,
                                          self.ANSWER_SECONDS + self.ANSWER_GRACE) + 20

        def listen():
            state["reply"] = ""
            state["started"] = time.time()
            threading.Thread(target=self._choice_worker, args=(state, options),
                             daemon=True).start()

        def poll():
            reply = state["reply"]
            if reply == "error":
                if not state.get("told"):
                    state["told"] = True
                    try:
                        dlg.hint.setText("مقدرتش أسمعك. اختار من الزرار.")
                    except Exception:                   # noqa: BLE001
                        pass
                return
            if time.time() > hard_deadline:
                timer.stop()
                dlg.reject()
                return
            if isinstance(reply, int):
                timer.stop()
                dlg.pick(reply)
                return
            if reply == "silence":
                timer.stop()
                dlg.reject()
                return
            if reply == "unclear":
                state["tries"] += 1
                if state["tries"] >= self.ANSWER_TRIES:
                    timer.stop()
                    dlg.reject()
                    return
                said = "مش سامع رد واضح. قول: «%s» ولا «%s»" % tuple(options)
                try:
                    dlg.hint.setText(said)
                except Exception:                   # noqa: BLE001
                    pass
                self._say(said)
                listen()
                return
            if state["started"] and time.time() - state["started"] > self.ANSWER_SECONDS + self.ANSWER_GRACE:
                state["reply"] = "silence"

        timer = QTimer(self)
        timer.setInterval(120)
        timer.timeout.connect(poll)
        timer.start()
        listen()
        try:
            ok = dlg.exec() == QDialog.Accepted
        finally:
            timer.stop()
            record["reply"] = state["reply"] if state["reply"] != "" else record["reply"]
            if state["reply"] in ("silence", "unclear"):
                self._say(self._nothing_done(state["reply"]))
        return dlg.chosen if ok and dlg.chosen else ""

    # the word an answer has to carry, per kind: the contact for a send or a call, the
    # verb for a close or a lock
    _ECHO_VERB = {"close": "اقفل", "lock": "اقفل", "system": "اقفل", "write": "اكتب",
                  "delete": "امسح"}

    def _echo_target(self, category: str, label: str, word: str) -> str:
        if category in ("send_message", "call"):
            return str(word or label or "")
        verb = self._ECHO_VERB.get(category)
        if verb:
            return verb
        return str((label or word or "").split()[0] if (label or word) else "")

    @staticmethod
    def _echo_hint(category: str, target: str) -> str:
        """The question again, in the shape the answer has to take."""
        if category in ("send_message", "call"):
            return f"مش سامع رد واضح. قول: أيوة {target}"
        return f"مش سامع رد واضح. قول: أيوة {target}"

    def _listen(self, role: str = "answer"):
        """One recording of an answer: the words, and the file they came from.

        Never the audio the command came from. Each question has its own source list, so
        the two-way question and the confirmation after it cannot take each other's
        recording: `which_source` answers the first, `answer_source` the second.
        """
        from . import ui_engine

        source = getattr(self, "which_source" if role == "which" else "answer_source", None)
        if isinstance(source, (list, tuple)):
            source = source.pop(0) if source else None
        if source is None and not (self.status or {}).get("mic"):
            # no recording was offered and this machine has no microphone: opening the
            # default input anyway is a device open that can hang instead of failing
            return "", "", "مفيش ميكروفون"
        try:
            if self._recogniser is None:
                self._recogniser = ui_engine.client_recogniser()
            got = ui_engine.listen_once(self.status, source=source,
                                        recogniser=self._recogniser) or {}
            if not got.get("ok"):
                # a listen that never happened is not a man who said nothing. Returning
                # an empty string here read as silence, and silence cancels, which is how
                # a broken microphone turned the question into a flash.
                return "", "", str(got.get("why") or "الصوت مش متاح دلوقتي")
            heard = got.get("heard")
            raw = getattr(heard, "raw", None) or {}
            text = str(raw.get("transcript") or getattr(heard, "text", "") or "")
            return text, str(got.get("wav") or ""), ""
        except Exception as exc:                        # noqa: BLE001
            return "", "", f"{type(exc).__name__}: {exc}"

    def _answer_worker(self, state: dict, kind: str, target: str):
        """One listen for the answer, off the drawing thread."""
        from . import answer as answer_mod, answers_model

        text, wav, failed = self._listen("answer")
        if failed:
            state["reply"] = "error"
            state["error"] = failed
            try:
                self.last_answer.setdefault("error", []).append(failed)
            except Exception:                           # noqa: BLE001
                pass
            return
        model_yes = None
        if wav and answers_model.available():
            p = answers_model.read(wav)
            if p is not None:
                state["p_yes"] = round(p, 4)
                model_yes = p >= answers_model.T_YES
        state["reply"] = answer_mod.read_answer(text, target, kind, model_yes=model_yes)
        state["heard_answer"] = text
        try:
            self.last_answer.setdefault("heard", []).append(text)
            if state.get("p_yes") is not None:
                self.last_answer.setdefault("p_yes", []).append(state["p_yes"])
        except Exception:                               # noqa: BLE001
            pass

    def _choice_worker(self, state: dict, options):
        """One listen for the which-question, read against the two options."""
        from . import answer as answer_mod

        text, _wav, failed = self._listen("which")
        if failed:
            state["reply"] = "error"
            state["error"] = failed
            return
        state["reply"] = answer_mod.read_choice(text, options)
        state["heard_answer"] = text
        try:
            self.last_answer.setdefault("heard", []).append(text)
        except Exception:                               # noqa: BLE001
            pass

    # ---------------------------------------------------------------- pictures
    def shot(self, path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.setFocus(Qt.OtherFocusReason)      # a blinking caret is noise in a still
        # let the rows that just arrived take their height before the picture is
        # taken, and keep the newest row inside the frame
        self.steps.activate()
        self.holder.adjustSize()
        QApplication.processEvents()
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        pix = self.grab()
        pix.save(path, "PNG")
        return path


class _Worker(QObject):
    """The engine runs here, off the drawing thread."""

    event = Signal(dict)
    finished = Signal(dict)

    def __init__(self, engine, task: str, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.task = task

    @Slot()
    def go(self):
        result = {"ok": False, "reason": "مفيش نتيجة"}
        try:
            result = self.engine.run(self.task, self.event.emit) or result
        except SystemExit as exc:
            result = {"ok": False, "reason": str(exc)}
            self.event.emit({"kind": "step_failed", "n": 1,
                             "caption": "البرنامج وقف قبل ما يبدأ",
                             "reason": str(exc)})
        except Exception as exc:                     # a crash is a shown failure
            result = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
            self.event.emit({"kind": "step_failed", "n": 1,
                             "caption": "حصل خطأ وأنا بنفّذ",
                             "reason": f"{type(exc).__name__}: {exc}"})
        finally:
            self.finished.emit(result if isinstance(result, dict) else {"ok": False})


# --------------------------------------------------------------------- the app

def wire_voice():
    """Hand the speech layer's client to the enrolment screen, once.

    One call, one place. If the layer is not on this machine the enrolment screen
    says so in his language instead of pretending to record, and the microphone
    reports itself unavailable rather than inviting him to a dead end.
    """
    try:
        from . import enrol, ui_engine
        got, why = ui_engine.voice_enrolment()
        if got is not None:
            enrol.configure(client=got)
        return why
    except Exception as exc:                            # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"


def build_app(argv=None):
    app = QApplication.instance() or QApplication(argv or sys.argv)
    app.setLayoutDirection(Qt.RightToLeft)
    load_fonts()
    app.setFont(f(10.5))
    wire_voice()
    return app


def open_window(engine, status: dict) -> Window:
    win = Window(engine, status)
    win.show()
    return win


def run_shots(engine, status: dict, out_dir: str, tasks=(), settle_ms: int = 900) -> list:
    """Take the window's picture in the states it can honestly reach on this machine.

    Real orders are typed into the real field and run through the real engine;
    nothing is drawn in by hand. The microphone state is whatever this machine
    reports, which on a runner with no microphone is 'unavailable'.
    """
    app = build_app([sys.argv[0]])
    win = open_window(engine, status)
    made: list[str] = []
    app.processEvents()
    QTimer.singleShot(400, lambda: None)
    _settle(app, 500)
    made.append(win.shot(os.path.join(out_dir, "01-idle.png")))

    for i, task in enumerate(tasks, start=2):
        win.field.setText(task)
        win.submit()
        _settle(app, settle_ms)
        deadline = time.time() + 120
        while win.busy and time.time() < deadline:
            _settle(app, 200)
        _settle(app, 400)
        made.append(win.shot(os.path.join(out_dir, f"{i:02d}-{_slug(task)}.png")))
    win.close()
    return made


def _slug(text: str) -> str:
    """An ASCII name for a picture, whatever language the order was in.

    `isalnum()` is true for Arabic letters, and that is how two screenshots in the shipped
    zip ended up with Arabic names and arrived on his machine as mojibake. The names of the
    files in the build are ASCII on purpose; the Arabic stays inside the picture.
    """
    keep = [c for c in text.strip()[:24] if c.isascii() and c.isalnum()]
    return "".join(keep)[:16].lower() or "step"


def _settle(app, ms: int):
    """Pump the event loop for a while without blocking the window."""
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)
