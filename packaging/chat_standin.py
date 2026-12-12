"""A chat window to drive, for the sender's proof.

Not a mock of the sender: a real window, drawn by Qt, with the four things a chat window
has - a search box, a list of people, a message box, a Send button - so the proof can
press the same buttons the real app will have. What it adds is a witness the real app
does not offer: every Send appends one line to `sends.txt` in the out folder, so "nothing
was sent" and "exactly one was sent" are counted from a file, not from the program's own
opinion.

    python packaging/chat_standin.py <outdir> [--rows ساره,ساري,مريم] [--title "..."]
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else "standin"
    rows = ["ساره", "ساري", "مريم"]
    title = "Nyxel chat stand-in"
    args = sys.argv[2:]
    for i, a in enumerate(args):
        if a == "--rows" and i + 1 < len(args):
            rows = [r for r in args[i + 1].split(",") if r]
        if a == "--title" and i + 1 < len(args):
            title = args[i + 1]
    os.makedirs(out, exist_ok=True)

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QApplication, QLabel, QLineEdit, QListWidget,
                                   QPushButton, QVBoxLayout, QWidget)

    app = QApplication(sys.argv[:1])
    win = QWidget()
    win.setWindowTitle(title)
    win.resize(440, 560)
    lay = QVBoxLayout(win)

    lay.addWidget(QLabel("المحادثات"))
    search = QLineEdit()
    search.setObjectName("search")
    search.setPlaceholderText("ابحث عن اسم")
    lay.addWidget(search)

    rows_w = QListWidget()
    rows_w.setObjectName("results")
    for r in rows:
        rows_w.addItem(r)
    lay.addWidget(rows_w)

    header = QLabel("")
    header.setObjectName("header")
    lay.addWidget(header)

    body = QLineEdit()
    body.setObjectName("message")
    body.setPlaceholderText("اكتب الرسالة")
    lay.addWidget(body)

    send = QPushButton("إرسال")
    send.setObjectName("send")
    lay.addWidget(send)

    bubble = QLabel("")
    bubble.setObjectName("bubble")
    bubble.setWordWrap(True)
    lay.addWidget(bubble)

    def on_row():
        item = rows_w.currentItem()
        header.setText(item.text() if item else "")

    def on_send():
        who = rows_w.currentItem().text() if rows_w.currentItem() else ""
        text = body.text()
        with open(os.path.join(out, "sends.txt"), "a", encoding="utf-8") as f:
            f.write(f"{who}\t{text}\t{datetime.now().isoformat(timespec='seconds')}\n")
        bubble.setText(text)
        body.clear()

    rows_w.itemClicked.connect(lambda _i: on_row())
    rows_w.itemSelectionChanged.connect(on_row)
    send.clicked.connect(on_send)
    search.setFocus(Qt.OtherFocusReason)

    win.show()
    print("standin up", flush=True)
    # a plain loop, so the process stays alive without owning the proof's event policy
    while True:
        app.processEvents()
        time.sleep(0.03)


if __name__ == "__main__":
    raise SystemExit(main())
