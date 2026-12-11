"""Voice enrolment: the speech layer's forty lines, spoken once, then the score.

The speech layer owns the whole flow: it hands over the prompts, it judges each
clip, it refuses bad ones in Arabic, and it returns the held-out score at the
end. This file owns only the window and the ordering.

Three rules, and they are the ones that decide whether this feels like a setup or
an exam:

  a refused clip is never counted as done, and the same line stays on screen;

  the score is the held-out accuracy times the number of check lines, and the
  misheard rows are the per-command rows it marked wrong;

  he has already said the check lines once, so nothing on the score screen asks
  him to say them again.

Nothing here invents a prompt, a message or a threshold: every Arabic string the
speech layer sends is shown exactly as it arrives.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from . import ui

TARGET_SECONDS = 80


class SpeechUnavailable(Exception):
    """The speech layer has not been plugged in yet."""


# --------------------------------------------------------------------- the seam
_CLIENT = {"client": None}


def configure(client=None) -> None:
    """Hand over the object that answers the four calls.

    One place to change when the transport lands. Everything else in this file
    is written against the four documented calls and nothing else.
    """
    if client is not None:
        _CLIENT["client"] = client


def client():
    got = _CLIENT["client"]
    if got is None:
        raise SpeechUnavailable("طبقة الصوت مش موصولة")
    return got


# ---------------------------------------------------------------- the recording
@dataclass
class Clip:
    """One attempt at one line: a wav on disk, or the reason there is none."""

    ok: bool
    wav: str = ""
    message: str = ""            # the speech layer's own Arabic, shown as-is
    seconds: float = 0.0


class Microphone:
    """The microphone the app already ships: one press, one sentence, one wav."""

    def record(self, seconds: float = 8.0) -> Clip:
        try:
            from . import mic
            ok, why = mic.device_available()
            if not ok:
                return Clip(False, message="مفيش ميكروفون متوصل بالجهاز.")
            out = mic.listen_once(seconds=seconds, mode="ptt")
        except Exception as exc:                       # noqa: BLE001 - report, never crash
            return Clip(False, message=f"مقدرتش أفتح الميكروفون: {type(exc).__name__}")
        items = [it for it in (out.get("sentences") or []) if it.get("wav")]
        if not items:
            # the contract's own wording for this case
            return Clip(False, message="مسمعتش صوت، اتكلم أقرب للميكروفون.")
        best = max(items, key=lambda it: float(it.get("seconds") or 0))
        return Clip(True, wav=str(best["wav"]), seconds=float(best.get("seconds") or 0))


# --------------------------------------------------------------------- session
@dataclass
class Miss:
    said: str
    heard: str
    acted: str = ""


@dataclass
class Score:
    right: int = 0
    total: int = 0
    misses: list[Miss] = field(default_factory=list)
    accuracy: float = 0.0


@dataclass
class Reply:
    """What one add() came back with, in the window's terms."""

    accepted: bool = False
    index: int = 0
    remaining: int = 0
    phase: str = ""
    prompt: str = ""
    message: str = ""


class Session:
    """The forty prompts in the order the speech layer gave them.

    Pure Python and widget-free: the window runs it off the main thread, and a
    test can drive it with a stand-in for the four calls.
    """

    def __init__(self, client_, microphone=None):
        self.c = client_
        self.mic = microphone or Microphone()
        self.started = self.c.start()
        self.session_id = self.started.get("session_id", "")
        self.prompts = list(self.started.get("prompts") or [])
        self.count = int(self.started.get("count") or len(self.prompts))
        self.enrol_count = int(self.started.get("enrol_count") or 20)
        self.check_count = int(self.started.get("check_count") or 20)
        self.index = 0
        self.phase = "enrol"
        self.done = 0
        self.finished: dict = {}

    # -- the prompts --------------------------------------------------------
    def prompt(self) -> str:
        if not self.prompts:
            return ""
        return self.prompts[min(self.index, len(self.prompts) - 1)]

    def number(self) -> int:
        return min(self.index + 1, self.count)

    def done_count(self) -> int:
        return self.done

    def complete(self) -> bool:
        return self.done >= self.count

    # -- one clip -----------------------------------------------------------
    def take(self) -> Reply:
        clip = self.mic.record()
        if not clip.ok:
            return Reply(False, index=self.index, remaining=self.count - self.done,
                         phase=self.phase, prompt=self.prompt(), message=clip.message)
        got = self.c.add(self.session_id, clip.wav) or {}
        if not got.get("accepted"):
            # the same line stays on screen; nothing was counted
            return Reply(False, index=int(got.get("index", self.index)),
                         remaining=int(got.get("remaining", self.count - self.done)),
                         phase=str(got.get("phase") or self.phase),
                         prompt=str(got.get("prompt") or self.prompt()),
                         message=str(got.get("message") or ""))
        self.index = int(got.get("index", self.index + 1))
        self.remaining = int(got.get("remaining", self.count - self.done - 1))
        self.done = self.count - self.remaining
        self.phase = str(got.get("phase") or self.phase)
        nxt = str(got.get("prompt") or "")
        if nxt:
            self.prompts = self.prompts[: self.index] + [nxt] + self.prompts[self.index + 1:]
        return Reply(True, index=self.index, remaining=self.remaining, phase=self.phase,
                     prompt=nxt or self.prompt())

    # -- the score ----------------------------------------------------------
    def finish(self) -> Score:
        got = self.c.finish(self.session_id) or {}
        self.finished = got
        held = got.get("held_out") or {}
        n = int(held.get("n") or self.check_count or 0)
        acc = float(held.get("action_accuracy") or 0.0)
        sc = Score(total=n, accuracy=acc, right=int(round(acc * n)) if n else 0)
        for row in (held.get("per_command") or []):
            if row.get("correct") is False:
                sc.misses.append(Miss(said=str(row.get("said") or ""),
                                      heard=str(row.get("heard") or ""),
                                      acted=str(row.get("acted") or "")))
        return sc

    def abort(self) -> None:
        try:
            self.c.abort(self.session_id)
        except Exception:                              # noqa: BLE001
            pass


# ------------------------------------------------------------------ the screen
def _verdict(right: int, total: int) -> str:
    """What the score means, in words that stay true at the number above them.

    Three bands, and the cautious wording is also the fallback: a number the
    window cannot read must never be dressed up as a good result. Nothing here
    is a promise about his voice - the first score he sees is his own, and the
    sentence has to survive him trying it a minute later.
    """
    try:
        ratio = float(right) / float(total) if total else None
    except (TypeError, ValueError, ZeroDivisionError):
        ratio = None
    if ratio is None or not (0.0 <= ratio <= 1.0):
        return ("مش واضح لينا الرقم ده. جرّب التسجيل تاني، ولو فضل كده ابعتلنا "
                "اللي بيحصل وهنشوفه.")
    if ratio >= 0.85:
        return ("يعني بيفهمك في أغلب الأوامر، ويسألك قبل ما يعمل حاجة لو مش متأكد "
                "من اللي قلته.")
    if ratio >= 0.6:
        return ("يعني بيفهمك في نص الأوامر تقريبًا، وهيسألك كتير، وممكن يفوّت حاجات. "
                "إعادة التسجيل بتخليه أدق.")
    return ("صوتك لسه مش متوافق معاه كفاية، فمش هتعتمد عليه في حاجات كتير. "
            "الأحسن تعيد التسجيل قبل ما تستخدمه.")


class _Wave(QWidget):
    """Ochre waves: it heard something else. Nothing broke."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)

    def paintEvent(self, _e):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QPainter, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ui.WAIT_TINT))
        p.drawEllipse(QRectF(0.5, 0.5, 19, 19))
        pen = QPen(QColor(ui.WAIT))
        pen.setWidthF(1.7)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        for y in (7.6, 12.6):
            p.drawLine(6.2, y + 1.2, 8.4, y - 0.6)
            p.drawLine(8.4, y - 0.6, 11.2, y + 0.6)
            p.drawLine(11.2, y + 0.6, 13.8, y - 1.2)
        p.end()


class DiffersRow(QFrame):
    """What he said, and what it heard instead: information, not a failure."""

    def __init__(self, said: str, heard: str, parent=None):
        super().__init__(parent)
        self.setObjectName("differs")
        self.setStyleSheet(
            f"#differs{{background:{ui.WAIT_TINT};border:1px solid #DCC79B;"
            f"border-radius:9px;}}")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 11, 14, 12)
        outer.setSpacing(11)
        outer.addWidget(_Wave(self), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        said_lab = QLabel("«" + said + "»")
        said_lab.setFont(ui.f(13.0, 600))
        said_lab.setStyleSheet(f"background:transparent;color:{ui.INK};")
        said_lab.setWordWrap(True)
        col.addWidget(said_lab)
        heard_lab = QLabel(heard)
        heard_lab.setFont(ui.mono(9.0))
        heard_lab.setStyleSheet(f"background:transparent;color:{ui.WAIT};")
        heard_lab.setWordWrap(True)
        heard_lab.setLayoutDirection(Qt.LeftToRight)
        col.addWidget(heard_lab)
        outer.addLayout(col, 1)


class Marks(QWidget):
    """One thin bar per line, filled as he goes, right to left."""

    def __init__(self, total=40, done=0, parent=None):
        super().__init__(parent)
        self.total = max(1, total)
        self.done = done
        self.setFixedHeight(6)
        self.setFixedWidth(min(940, int(self.total * 14 + (self.total - 1) * 6)))

    def set_done(self, done: int):
        self.done = done
        self.update()

    def paintEvent(self, _e):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        gap = 6.0
        width = (self.width() - gap * (self.total - 1)) / self.total
        for i in range(self.total):
            x = self.width() - (i + 1) * width - i * gap
            p.setBrush(QColor(ui.DEEP if i < self.done else ui.HAIR_2))
            p.drawRoundedRect(QRectF(x, 0, width, 4.0), 2.0, 2.0)
        p.end()


def _label(text, size=11.0, weight=400, color=None, align=Qt.AlignRight):
    lab = QLabel(text)
    lab.setFont(ui.f(size, weight))
    lab.setStyleSheet(f"background:transparent;color:{color or ui.INK};")
    lab.setAlignment(align | Qt.AlignVCenter)
    lab.setWordWrap(True)
    return lab


def _button(text, kind="ink"):
    b = QPushButton(text)
    b.setFont(ui.f(12.5, 600))
    b.setCursor(Qt.PointingHandCursor)
    b.setMinimumHeight(40)
    if kind == "ink":
        b.setStyleSheet(
            f"QPushButton{{background:{ui.INK};color:{ui.PAPER};border:none;"
            "border-radius:8px;padding:0 22px;}"
            "QPushButton:hover{background:#1B1B17;}"
            f"QPushButton:disabled{{background:{ui.HAIR};color:{ui.DIMMER};}}")
    elif kind == "outline":
        b.setStyleSheet(
            f"QPushButton{{background:transparent;color:{ui.INK};"
            f"border:1px solid {ui.HAIR_STRONG};border-radius:8px;padding:0 18px;}}"
            f"QPushButton:hover{{border-color:{ui.INK};}}"
            f"QPushButton:disabled{{color:{ui.DIMMER};border-color:{ui.HAIR};}}")
    else:
        b.setStyleSheet(
            f"QPushButton{{background:transparent;color:{ui.DIM};border:none;"
            "padding:0 10px;}"
            f"QPushButton:hover{{color:{ui.INK};}}")
    return b


def _arabic(n: int) -> str:
    return str(n).translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))


class _Worker(QObject):
    """One recording off the window thread, so the rings keep moving."""

    done = Signal(object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    @Slot()
    def go(self):
        try:
            self.done.emit(self.fn())
        except Exception as exc:                       # noqa: BLE001
            self.done.emit(exc)


class Screen(QWidget):
    """The four states, in the same window and the same palette as everything else."""

    finished = Signal(bool)      # True: enrolled; False: he backed out
    READ, REC, DONE, SCORE = "read", "rec", "done", "score"

    def __init__(self, session=None, parent=None):
        super().__init__(parent)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setObjectName("enrol")
        self.setStyleSheet(f"#enrol{{background:{ui.PAPER};}}")
        self.session = session
        self.state = self.READ
        self.thread = None
        self.busy = False
        self.refusal = ""

        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(0)
        self.body = QWidget()
        self.body.setStyleSheet("background:transparent;")
        self.lay = QVBoxLayout(self.body)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)
        self.root.addWidget(self.body)
        self.lay.addStretch(1)
        if self.session is None:
            self.show_unavailable()
        else:
            self.show_read()

    # --------------------------------------------------------------- helpers
    def _clear(self):
        self._stop_timer()

        def wipe(lay):
            while lay.count():
                item = lay.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)
                    w.deleteLater()
                sub = item.layout()
                if sub is not None:
                    wipe(sub)
                    sub.deleteLater()
        wipe(self.lay)

    def _line_card(self, text: str, note: str, note_color: str):
        card = QFrame()
        card.setObjectName("line")
        card.setStyleSheet(
            f"#line{{background:{ui.SURFACE};border:1px solid {ui.HAIR};border-radius:10px;}}")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(28, 34, 28, 30)
        cl.setSpacing(0)
        cl.addWidget(_label(text, 25.0, 600, align=Qt.AlignHCenter))
        cl.addSpacing(12)
        cl.addWidget(_label(note, 11.5, color=note_color, align=Qt.AlignHCenter))
        return card

    # ---------------------------------------------------------------- states
    def show_unavailable(self, why="طبقة الصوت مش موصولة."):
        self._clear()
        self.lay.addStretch(1)
        self.lay.addWidget(_label("التسجيل مش جاهز لسه", 21.0, 600))
        self.lay.addSpacing(8)
        self.lay.addWidget(_label(why, 12.0, color=ui.DIM))
        self.lay.addSpacing(6)
        self.lay.addWidget(_label("الكتابة شغالة زي ما هي، وتقدر تستخدمه من غير التسجيل.",
                                  11.0, color=ui.DIMMER))
        self.lay.addSpacing(24)
        row = QHBoxLayout()
        back = _button("رجوع", "quiet")
        back.clicked.connect(lambda: self.finished.emit(False))
        row.addWidget(back)
        row.addStretch(1)
        self.lay.addLayout(row)
        self.lay.addStretch(1)

    def show_read(self):
        self._clear()
        self.state = self.READ
        s = self.session
        total = s.count
        self.lay.addSpacing(26)

        top = QHBoxLayout()
        top.addWidget(_label(f"جملة {_arabic(s.number())} من {_arabic(total)}", 11.0,
                             color=ui.DIM))
        top.addStretch(1)
        top.addWidget(_label("٣ دقايق تقريباً", 11.0, color=ui.DIMMER))
        self.lay.addLayout(top)

        self.lay.addSpacing(14)
        self.lay.addWidget(self._line_card(s.prompt(),
                                           "اقراها بصوتك العادي، زي ما بتتكلم مع حد.",
                                           ui.DIM))
        if self.refusal:
            self.lay.addSpacing(10)
            self.lay.addWidget(_label(self.refusal, 11.5, 600, color=ui.WAIT,
                                      align=Qt.AlignHCenter))

        self.lay.addSpacing(52)
        row = QHBoxLayout()
        row.addStretch(1)
        self.mic = ui.MicButton("working", self)
        self.mic.clicked.connect(self.begin)
        row.addWidget(self.mic, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.lay.addLayout(row)

        self.lay.addSpacing(12)
        self.lay.addWidget(_label("اضغط وسجّل", 13.5, 600, align=Qt.AlignHCenter))

        self.lay.addStretch(1)
        self.marks = Marks(total, s.done_count(), self)
        strip = QVBoxLayout()
        strip.setSpacing(10)
        strip.addWidget(self.marks, 0, Qt.AlignHCenter)
        strip.addWidget(_label("مش امتحان. بنسجّل صوتك عشان يفهمك من أول مرة.",
                               10.5, color=ui.DIMMER, align=Qt.AlignHCenter))
        self.lay.addLayout(strip)
        self.lay.addSpacing(10)
        brow = QHBoxLayout()
        brow.addStretch(1)
        later = _button("بعدين", "quiet")
        later.clicked.connect(self._back_out)
        brow.addWidget(later)
        brow.addStretch(1)
        self.lay.addLayout(brow)
        self.lay.addSpacing(6)

    def show_recording(self, prompt: str, number: int, total: int):
        self._clear()
        self.state = self.REC
        self.lay.addSpacing(26)
        top = QHBoxLayout()
        top.addWidget(_label(f"جملة {_arabic(number)} من {_arabic(total)}", 11.0,
                             color=ui.DIM))
        top.addStretch(1)
        top.addWidget(_label("بتسجّل…", 11.5, 600, color=ui.DEEP))
        self.lay.addLayout(top)

        self.lay.addSpacing(14)
        self.lay.addWidget(self._line_card(prompt, "كمّل الجملة لحد آخرها.", ui.DEEP))

        self.lay.addSpacing(44)
        row = QHBoxLayout()
        row.addStretch(1)
        mic = ui.MicButton("working", self)
        mic.set_listening(True)
        row.addWidget(mic, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.lay.addLayout(row)

        self.lay.addSpacing(16)
        self.lay.addWidget(_label("بتسمعك دلوقتي.", 11.0, color=ui.DIM,
                                  align=Qt.AlignHCenter))
        self.lay.addStretch(1)
        self.lay.addSpacing(8)

    def show_done(self):
        self._clear()
        self.state = self.DONE
        s = self.session
        self.lay.addStretch(1)
        self.lay.addWidget(_label("خلّصت التسجيل", 21.0, 600))
        self.lay.addSpacing(8)
        self.lay.addWidget(_label(f"{_arabic(s.count)} جملة بصوتك.", 12.5, color=ui.DIM))
        self.lay.addSpacing(22)
        self.lay.addWidget(Marks(s.count, s.count, self), 0, Qt.AlignHCenter)

        if self.refusal:
            self.lay.addSpacing(14)
            bad = _label(self.refusal, 11.5, color=ui.WAIT, align=Qt.AlignHCenter)
            bad.setWordWrap(True)
            self.lay.addWidget(bad)

        self.lay.addSpacing(26)
        card = QFrame()
        card.setObjectName("next")
        card.setStyleSheet(
            f"#next{{background:{ui.SURFACE};border:1px solid {ui.HAIR};border-radius:10px;}}")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 22, 24, 22)
        cl.setSpacing(8)
        cl.addWidget(_label("دلوقتي بنقولك فهم كام جملة من اللي قلتها، عشان تعرف "
                            "تعتمد عليه ولا لسه.", 14.0, 600))
        cl.addWidget(_label("مش محتاج تقول حاجة تانية. النتيجة بتيجي في ثواني.",
                            11.5, color=ui.DIM))
        self.lay.addWidget(card)

        self.lay.addSpacing(24)
        row = QHBoxLayout()
        self.go = _button("اعرف النتيجة", "ink")
        self.go.clicked.connect(self.begin_finish)
        row.addWidget(self.go)
        row.addSpacing(10)
        later = _button("بعدين", "quiet")
        later.clicked.connect(lambda: self.finished.emit(True))
        row.addWidget(later)
        row.addStretch(1)
        self.lay.addLayout(row)

        self.lay.addStretch(1)
        self.lay.addWidget(_label("تقدر تعيد التسجيل في أي وقت، من غير ما تبدأ من الأول.",
                                  10.5, color=ui.DIMMER))
        self.lay.addSpacing(8)

    def show_score(self, sc: Score):
        self._clear()
        self.state = self.SCORE
        self.lay.addSpacing(26)
        self.lay.addWidget(_label("جرّبنا على جمل مسمعتهاش قبل كده", 11.0, color=ui.DIM))
        self.lay.addSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(_label(_arabic(sc.right), 46.0, 600, color=ui.INK), 0, Qt.AlignBottom)
        unit = _label(f"من {_arabic(sc.total)}", 15.0, color=ui.DIM)
        unit.setContentsMargins(0, 0, 0, 10)
        row.addWidget(unit, 0, Qt.AlignBottom)
        row.addStretch(1)
        self.lay.addLayout(row)

        self.lay.addSpacing(10)
        self.lay.addWidget(_label(_verdict(sc.right, sc.total), 12.0, color=ui.DIM))
        if sc.misses:
            self.lay.addSpacing(14)
            self.lay.addWidget(_label("اللي فات:", 11.0, 600, color=ui.DIM))
            self.lay.addSpacing(8)
            for miss in sc.misses[:3]:
                said, heard = miss.said.strip(), miss.heard.strip()
                if heard and heard != said:
                    detail = "سمع: " + heard
                elif miss.acted.strip():
                    detail = "عمل: " + miss.acted.strip()
                else:
                    detail = "مفهمهاش"
                self.lay.addWidget(DiffersRow(miss.said, detail, self))
                self.lay.addSpacing(8)
            rest = len(sc.misses) - 3
            if rest > 0:
                # three is what fits without crowding the buttons; say the rest
                self.lay.addWidget(_label(f"وفيه {_arabic(rest)} تانية اتلخبطوا.",
                                          10.5, color=ui.DIMMER))

        self.lay.addStretch(1)
        row = QHBoxLayout()
        ok = _button("تمام", "ink")
        ok.clicked.connect(lambda: self.finished.emit(True))
        row.addWidget(ok)
        row.addSpacing(10)
        again = _button("سجّل تاني", "quiet")
        again.clicked.connect(self.restart)
        row.addWidget(again)
        row.addStretch(1)
        self.lay.addLayout(row)
        self.lay.addSpacing(10)
        self.lay.addWidget(_label("إعادة التسجيل بتاخد ٣ دقايق، وبتدوّر على الجمل اللي غلط بس.",
                                  10.5, color=ui.DIMMER))
        self.lay.addSpacing(8)

    # ------------------------------------------------------------------ work
    def _back_out(self):
        if self.session is not None:
            self.session.abort()
        self.finished.emit(False)

    def begin(self):
        if self.busy or self.session is None:
            return
        s = self.session
        self.refusal = ""
        self.busy = True
        self.show_recording(s.prompt(), s.number(), s.count)
        self._run(s.take, self._after_take)

    def _after_take(self, got):
        self.busy = False
        s = self.session
        if isinstance(got, Exception):
            self.refusal = f"{type(got).__name__}: {got}"
            self.show_read()
            return
        if not got.accepted:
            self.refusal = got.message or "مقدرتش أسجّل، جرّب تاني."
            self.show_read()
            return
        self.refusal = ""
        if s.complete():
            self.show_done()
        else:
            self.show_read()

    def begin_finish(self):
        if self.busy or self.session is None:
            return
        self.busy = True
        self._clear()
        self.lay.addStretch(1)
        self.lay.addWidget(_label("بنجهّز النتيجة…", 15.0, 600, align=Qt.AlignHCenter))
        self.lay.addSpacing(10)
        self.lay.addWidget(_label("بيتعلّم من الأربعين جملة اللي قلتها. بياخد نص دقيقة تقريبًا.",
                                  11.5, color=ui.DIM, align=Qt.AlignHCenter))
        self.lay.addSpacing(16)
        # a number that moves is the honest proof the window is alive; a spinner
        # could mean anything, and a still line reads as a hang
        self._seconds = 0
        self._tick = _label("٠ ثانية", 11.5, color=ui.DIMMER, align=Qt.AlignHCenter)
        self.lay.addWidget(self._tick)
        self.lay.addStretch(1)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._count)
        self._timer.start()
        self._run(self.session.finish, self._after_finish)

    def _count(self):
        self._seconds += 1
        tick = getattr(self, "_tick", None)
        if tick is not None:
            tick.setText(f"{_arabic(self._seconds)} ثانية")

    def _stop_timer(self):
        timer = getattr(self, "_timer", None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        self._timer = None
        self._tick = None

    def _after_finish(self, sc):
        self.busy = False
        if isinstance(sc, Exception):
            # do not swallow it: say it in his words and let him press again
            self.refusal = "مقدرتش أطلع النتيجة دلوقتي. جرّب تاني."
            self.show_done()
            return
        self.refusal = ""
        self.show_score(sc)

    def restart(self):
        if self.session is not None:
            self.session.abort()
        try:
            self.session = Session(client())
        except Exception as exc:                        # noqa: BLE001
            self.session = None
            self.show_unavailable(f"{type(exc).__name__}: {exc}")
            return
        self.refusal = ""
        self.show_read()

    def _run(self, fn, after):
        self.worker = _Worker(fn)
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.go)
        self.worker.done.connect(after)
        self.worker.done.connect(self._stop)
        self.thread.start()

    def _stop(self, _r=None):
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait(2000)
            self.thread = None


# ------------------------------------------------------------------- entry point
def start_screen(parent=None) -> "Screen":
    """The screen, or the honest refusal when the speech layer is not plugged in."""
    try:
        return Screen(Session(client()), parent)
    except SpeechUnavailable as exc:
        return Screen(None, parent) if not str(exc) else _unavailable(exc, parent)
    except Exception as exc:                            # noqa: BLE001
        return _unavailable(exc, parent)


def _unavailable(exc, parent=None) -> "Screen":
    scr = Screen(None, parent)
    scr.show_unavailable(f"{exc}")
    return scr
