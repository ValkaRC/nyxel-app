"""A simulated Android phone: screens, state machine, and real uiautomator XML.

The simulator exists because this build machine has no KVM and no adb, so a
real emulator cannot boot. It is a *device backend*, not a mock of the agent:
it renders a phone, answers taps, and exports the same XML that
`adb shell uiautomator dump` produces, so `aphone/uia.py` parses it unchanged.
"""
from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr

W, H = 1080, 2400
PKG_WA = "com.whatsapp"
PKG_LAUNCHER = "com.google.android.apps.nexuslauncher"


def N(cls, bounds, text="", desc="", rid="", clickable=False, scrollable=False,
      style=None, act=None, children=None, package=PKG_WA, focused=False, checked=False):
    return {
        "class": cls,
        "bounds": list(bounds),
        "text": text,
        "desc": desc,
        "rid": rid,
        "clickable": clickable,
        "scrollable": scrollable,
        "focused": focused,
        "checked": checked,
        "style": style or {},
        "act": act,
        "package": package,
        "children": children or [],
    }


def T(bounds, text, size=44, bold=False, color="#111B21", align="right", pad=0, **kw):
    st = {"kind": "text", "size": size, "bold": bold, "color": color, "align": align, "pad": pad}
    st.update(kw)
    return N("android.widget.TextView", bounds, text=text, style=st)


def ICON(bounds, name, color="#111B21", width=5, desc="", act=None, clickable=False, rid=""):
    return N("android.widget.ImageButton" if clickable else "android.widget.ImageView", bounds,
             desc=desc, rid=rid, clickable=clickable, act=act,
             style={"kind": "icon", "icon": name, "color": color, "width": width})


def status_bar(bg="#008069"):
    return N("android.widget.FrameLayout", (0, 0, W, 96), style={"kind": "statusbar", "time": "9:41",
                                                                 "color": "#ffffff"})


APPS = [
    ("واتساب", "#25D366", "chat"),
    ("الرسائل", "#4285F4", "chat"),
    ("الهاتف", "#34A853", "call"),
    ("الكاميرا", "#5F6368", "camera"),
    ("الصور", "#EA4335", "plus"),
    ("المتصفح", "#1A73E8", "search"),
    ("التقويم", "#1967D2", "clock"),
    ("الإعدادات", "#5F6368", "tabs"),
]


class SimPhone:
    """One simulated device. `tree()` is the accessibility tree, `tap()` drives it."""

    def __init__(self):
        self.screen = "home"
        self.dialog: str | None = None
        self.query = ""
        self.typed = ""
        self.chat: str | None = None
        self.input_focused = False
        self.scroll_offset = 0
        self.log: list[str] = []
        self.messages = {
            "مريم": [
                ("in", "السلام عليكم، إنت فين؟", "9:12"),
                ("out", "في الطريق", "9:14"),
                ("in", "طيب، أشوفك هناك", "9:15"),
            ],
            "أحمد": [("in", "الفاتورة وصلت؟", "8:40")],
            "فريق العمل": [("in", "الاجتماع بكرة الساعة ١٠", "7:55")],
        }
        self.opened_wa = False

    # ------------------------------------------------------------------ taps
    def tap(self, x: int, y: int) -> str:
        node = self._hit(self.tree(), x, y)
        if not node or not node.get("act"):
            self.log.append(f"tap({x},{y}) -> nothing")
            return "miss"
        return self._run(node["act"])

    def _hit(self, node: dict, x: int, y: int) -> dict | None:
        best = None
        x1, y1, x2, y2 = node["bounds"]
        if not (x1 <= x <= x2 and y1 <= y <= y2):
            return None
        for ch in node.get("children", []):
            r = self._hit(ch, x, y)
            if r and (r.get("act") or r.get("clickable")):
                best = r
        if best:
            return best
        return node

    def _run(self, act: str) -> str:
        self.log.append(act)
        if self.dialog:
            if act == "skip_update":
                self.dialog = None
                return "dialog dismissed"
            if act == "do_update":
                self.dialog = None
                return "update started (sim)"
            return "blocked by dialog"
        if act == "open:whatsapp":
            self.screen = "chatlist"
            if not self.opened_wa:
                self.opened_wa = True
                self.dialog = "update"
            return "opened whatsapp"
        if act == "search":
            self.screen = "search"
            return "search opened"
        if act.startswith("openchat:"):
            self.chat = act.split(":", 1)[1]
            self.screen = "chat"
            self.typed = ""
            self.input_focused = False
            return f"opened chat {self.chat}"
        if act == "focus_input":
            self.input_focused = True
            return "input focused"
        if act == "send":
            if self.typed.strip():
                self.messages.setdefault(self.chat, []).append(("out", self.typed.strip(), "9:41"))
                self.typed = ""
                self.input_focused = False
                return "message sent"
            return "nothing to send"
        if act == "back":
            self.screen = {"search": "chatlist", "chat": "chatlist", "chatlist": "home"}.get(self.screen, "home")
            return "back"
        if act == "toggle_tab":
            return "tab (sim)"
        return act

    def type_text(self, s: str) -> str:
        if self.screen == "search":
            self.query += s
            return "typed into search"
        if self.screen == "chat":
            self.typed += s
            return "typed into message"
        return "no field"

    def scroll(self, direction: str) -> str:
        self.scroll_offset = max(0, self.scroll_offset + (300 if direction == "up" else -300))
        return "scrolled"

    # ----------------------------------------------------------------- trees
    def tree(self) -> dict:
        if self.screen == "home":
            root = self._home()
        elif self.screen == "chatlist":
            root = self._chatlist()
        elif self.screen == "search":
            root = self._search()
        else:
            root = self._chat()
        if self.dialog:
            root = self._with_dialog(root)
        return root

    def _home(self) -> dict:
        kids = [
            N("android.widget.ImageView", (0, 0, W, H), style={"kind": "wallpaper"}),
            status_bar(),
            T((80, 300, W - 80, 440), "9:41", size=190, bold=True, color="#ffffff", align="left", latin=True),
            T((80, 450, W - 80, 510), "الخميس، ١٠ ديسمبر", size=44, color="#E8F0F5"),
            T((80, 520, W - 80, 570), "مشمس ٢٣", size=38, color="#C9D8E2"),
        ]
        x0, y0 = 90, 700
        for i, (name, color, icon) in enumerate(APPS):
            col, row = i % 4, i // 4
            x = x0 + col * 245
            y = y0 + row * 300
            kids.append(N("android.widget.TextView", (x, y, x + 150, y + 150), desc=name,
                          clickable=True, act="open:whatsapp" if name == "واتساب" else "noop",
                          package=PKG_LAUNCHER, style={"kind": "fill", "radius": 34, "fill": color},
                          children=[ICON((x + 30, y + 30, x + 120, y + 120), icon, "#ffffff", 6)]))
            kids.append(N("android.widget.TextView", (x - 10, y + 160, x + 160, y + 215),
                          style={"kind": "text", "label": name, "size": 34, "color": "#ffffff",
                                 "align": "center"}))
        dock = [("الهاتف", "call"), ("الرسائل", "chat"), ("المتصفح", "search"), ("الكاميرا", "camera")]
        for i, (name, icon) in enumerate(dock):
            x = x0 + i * 245
            kids.append(N("android.widget.TextView", (x, 2080, x + 150, 2230), desc=name, clickable=True,
                          package=PKG_LAUNCHER, style={"kind": "fill", "radius": 34, "fill": "#2A4557"},
                          children=[ICON((x + 30, 2110, x + 120, 2200), icon, "#ffffff", 6)]))
        kids.append(N("android.widget.FrameLayout", (0, 2330, W, H), style={"kind": "nav"}))
        return N("android.widget.FrameLayout", (0, 0, W, H), children=kids, package=PKG_LAUNCHER)

    def _chatlist(self) -> dict:
        kids = [
            N("android.widget.FrameLayout", (0, 96, W, 300), style={"kind": "appbar"}),
            status_bar(),
            T((40, 110, W - 340, 290), "واتساب", size=62, bold=True, color="#ffffff", align="right"),
            ICON((W - 300, 140, W - 200, 260), "search", "#ffffff", 5, desc="بحث",
                 clickable=True, act="search", rid="menuitem_search"),
            ICON((W - 190, 140, W - 90, 260), "menu", "#ffffff", 5, desc="المزيد من الخيارات", clickable=True,
                 act="menu", rid="menuitem_more"),
            T((W - 400, 320, W - 40, 400), "المحادثات", size=42, bold=True, color="#008069", align="right"),
            T((W - 640, 320, W - 420, 400), "الحالات", size=42, color="#667781", align="right"),
            T((W - 880, 320, W - 660, 400), "المكالمات", size=42, color="#667781", align="right"),
            N("android.widget.FrameLayout", (0, 410, W, 414), style={"kind": "fill", "fill": "#008069"}),
        ]
        y = 430
        rows = [
            ("مريم", "طيب، أشوفك هناك", "9:15", 2, "#7B61A8"),
            ("أحمد", "الفاتورة وصلت؟", "8:40", 0, "#2E7D8F"),
            ("فريق العمل", "الاجتماع بكرة الساعة ١٠", "7:55", 0, "#B07A3E"),
            ("أمي", "اتصل بي لما توصل", "أمس", 1, "#9C4F63"),
            ("البنك الأهلي", "تمت عملية شراء بمبلغ ٢٤٠ ج.م", "أمس", 0, "#3F5C8A"),
        ]
        for name, prev, time_s, unread, color in rows:
            kids.append(N("android.widget.LinearLayout", (0, y, W, y + 190), clickable=True,
                          act=f"openchat:{name}" if name in self.messages else "noop",
                          children=[
                              N("android.widget.FrameLayout", (W - 200, y + 35, W - 60, y + 175),
                                style={"kind": "avatar", "fill": color, "initial": name[0]}),
                              T((160, y + 34, W - 220, y + 92), name, size=44, bold=True),
                              T((160, y + 100, W - 220, y + 158), prev, size=38, color="#667781"),
                              T((40, y + 34, 150, y + 80), time_s, size=32, color="#667781", align="left"),
                          ]))
            if unread:
                kids.append(N("android.widget.TextView", (44, y + 96, 104, y + 156),
                              style={"kind": "badge", "label": str(unread), "fill": "#25D366"}))
            kids.append(N("android.widget.FrameLayout", (W - 220, y + 188, W, y + 190),
                          style={"kind": "divider"}))
            y += 190
        kids.append(N("android.widget.ImageButton", (60, 2120, 240, 2300), desc="محادثة جديدة",
                      clickable=True, act="newchat", rid="fabs",
                      style={"kind": "fab", "icon": "chat"}))
        kids.append(N("android.widget.FrameLayout", (0, 2330, W, H), style={"kind": "nav"}))
        return N("android.widget.FrameLayout", (0, 0, W, H), children=kids)

    def _search(self) -> dict:
        kids = [
            status_bar(),
            N("android.widget.FrameLayout", (0, 96, W, 280), style={"kind": "appbar"}),
            ICON((W - 130, 130, W - 50, 250), "back", "#ffffff", 5, desc="رجوع", clickable=True, act="back"),
            N("android.widget.EditText", (40, 120, W - 170, 260), text=self.query,
              desc="بحث", clickable=True, act="focus_input", focused=True, rid="search_input",
              style={"kind": "fill", "radius": 60, "fill": "#ffffff"}),
            T((40, 120, W - 170, 260), self.query or "بحث", size=40, color="#111B21" if self.query else "#667781",
              align="right", pad=60),
        ]
        y = 320
        results = [n for n in self.messages if self.query and self.query.strip() in n]
        if not self.query:
            kids.append(T((60, y + 40, W - 60, y + 110), "جهات الاتصال الأخيرة", size=38, color="#667781"))
            results = list(self.messages)
            y += 130
        if not results:
            kids.append(T((60, y + 60, W - 60, y + 140), "لا توجد نتائج", size=42, color="#667781", align="center"))
        for name in results:
            kids.append(N("android.widget.LinearLayout", (0, y, W, y + 170), clickable=True,
                          act=f"openchat:{name}", children=[
                              N("android.widget.FrameLayout", (W - 190, y + 20, W - 60, y + 150),
                                style={"kind": "avatar", "fill": "#7B61A8", "initial": name[0]}),
                              T((120, y + 50, W - 210, y + 120), name, size=44),
                          ]))
            y += 170
        kids.append(N("android.widget.FrameLayout", (0, 1860, W, H), style={"kind": "keyboard", "space": "مسافة"}))
        return N("android.widget.FrameLayout", (0, 0, W, H), children=kids)

    def _chat(self) -> dict:
        msgs = self.messages.get(self.chat or "", [])
        kids = [
            status_bar(),
            N("android.widget.FrameLayout", (0, 96, W, 280), style={"kind": "appbar"}),
            ICON((W - 120, 130, W - 40, 250), "back", "#ffffff", 5, desc="رجوع", clickable=True, act="back"),
            N("android.widget.FrameLayout", (W - 250, 120, W - 140, 250),
              style={"kind": "avatar", "fill": "#7B61A8", "initial": (self.chat or "؟")[0]}),
            T((W - 640, 120, W - 270, 190), self.chat or "", size=42, bold=True, color="#ffffff"),
            T((W - 640, 185, W - 270, 235), "متصل الآن", size=30, color="#D5E9E4"),
            ICON((240, 140, 330, 240), "call", "#ffffff", 5, desc="مكالمة صوتية", clickable=True, act="call"),
            ICON((120, 140, 210, 240), "video", "#ffffff", 5, desc="مكالمة فيديو", clickable=True, act="video"),
            ICON((20, 140, 110, 240), "menu", "#ffffff", 5, desc="المزيد من الخيارات", clickable=True, act="menu"),
        ]
        y = 320
        kids.append(N("android.widget.FrameLayout", (0, 300, W, 1720), scrollable=True,
                      style={"kind": "fill", "fill": "#EFEAE3"}, children=[]))
        for kind, body, time_s in msgs[-6:]:
            out = kind == "out"
            lines = max(1, (len(body) // 34) + 1)
            h = 70 + lines * 60
            w = min(W - 120, 260 + len(body) * 20)
            x2 = W - 40 if not out else 60 + w
            x1 = x2 - w
            kids.append(N("android.widget.TextView", (x1, y, x2, y + h), text=body, clickable=False,
                          style={"kind": "bubble", "out": out, "time": time_s, "size": 42}))
            y += h + 22
        # input row
        kids.append(N("android.widget.FrameLayout", (0, 1720, W, 1860), style={"kind": "fill", "fill": "#EFEAE3"}))
        kids.append(N("android.widget.EditText", (150, 1740, W - 130, 1845), text=self.typed,
                      desc="رسالة" if not self.typed else "", clickable=True, act="focus_input",
                      rid="entry", focused=self.input_focused,
                      style={"kind": "fill", "radius": 50, "fill": "#ffffff"}))
        kids.append(T((200, 1740, W - 140, 1845), self.typed or "رسالة", size=40,
                      color="#111B21" if self.typed else "#667781", align="right", pad=30))
        kids.append(ICON((W - 120, 1748, W - 30, 1838), "attach", "#667781", 4, desc="إرفاق",
                         clickable=True, act="attach"))
        if self.typed.strip():
            kids.append(N("android.widget.ImageButton", (20, 1722, 140, 1852), desc="إرسال",
                          clickable=True, act="send", rid="send",
                          style={"kind": "fab", "icon": "send", "fill": "#25D366"}))
        else:
            kids.append(ICON((30, 1748, 130, 1838), "mic", "#667781", 4, desc="رسالة صوتية",
                             clickable=True, act="voice"))
        kids.append(N("android.widget.FrameLayout", (0, 1860, W, H), style={"kind": "keyboard"}))
        return N("android.widget.FrameLayout", (0, 0, W, H), children=kids)

    def _with_dialog(self, root: dict) -> dict:
        overlay = N("android.widget.FrameLayout", (0, 0, W, H), style={"kind": "dim", "alpha": 0.55},
                    children=[
                        N("android.widget.LinearLayout", (90, 820, W - 90, 1420),
                          style={"kind": "fill", "radius": 40, "fill": "#ffffff"}, children=[
                              T((130, 880, W - 130, 960), "تحديث واتساب", size=48, bold=True, align="right"),
                              T((130, 980, W - 130, 1180),
                                "يتوفر إصدار جديد من واتساب. حدّث الآن للحصول على أحدث الميزات وإصلاحات الأمان.",
                                size=38, color="#3B4A54", wrap=True, align="right"),
                              N("android.widget.Button", (620, 1250, W - 130, 1370), text="تخطي",
                                clickable=True, act="skip_update",
                                style={"kind": "fill", "radius": 20, "fill": "#E7F8F0"}),
                              N("android.widget.TextView", (640, 1270, W - 150, 1350),
                                style={"kind": "text", "label": "تخطي", "size": 42, "bold": True,
                                       "color": "#008069", "align": "center"}),
                              N("android.widget.Button", (300, 1250, 590, 1370), text="تحديث",
                                clickable=True, act="do_update",
                                style={"kind": "fill", "radius": 20, "fill": "#25D366"}),
                              N("android.widget.TextView", (320, 1270, 570, 1350),
                                style={"kind": "text", "label": "تحديث", "size": 42, "bold": True,
                                       "color": "#ffffff", "align": "center"}),
                          ]),
                    ])
        root = dict(root)
        root["children"] = list(root["children"]) + [overlay]
        return root

    # ------------------------------------------------------------------ xml
    def to_xml(self) -> str:
        return tree_to_xml(self.tree())


def tree_to_xml(root: dict) -> str:
    """Emit the exact shape `adb shell uiautomator dump` produces."""
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<hierarchy rotation="0">\n']

    def walk(node: dict, depth: int, index: int) -> None:
        b = node["bounds"]
        attrs = {
            "index": str(index),
            "text": node.get("text", ""),
            "resource-id": node.get("rid", ""),
            "class": node.get("class", ""),
            "package": node.get("package", PKG_WA),
            "content-desc": node.get("desc", ""),
            "checkable": "false",
            "checked": "true" if node.get("checked") else "false",
            "clickable": "true" if node.get("clickable") else "false",
            "enabled": "true",
            "focusable": "true" if node.get("clickable") else "false",
            "focused": "true" if node.get("focused") else "false",
            "scrollable": "true" if node.get("scrollable") else "false",
            "long-clickable": "false",
            "password": "false",
            "selected": "false",
            "bounds": f"[{b[0]},{b[1]}][{b[2]},{b[3]}]",
        }
        pad = "  " * (depth + 1)
        attr_s = " ".join(f"{k}={quoteattr(v)}" for k, v in attrs.items())
        kids = node.get("children", [])
        if kids:
            out.append(f"{pad}<node {attr_s}>\n")
            for i, ch in enumerate(kids):
                walk(ch, depth + 1, i)
            out.append(f"{pad}</node>\n")
        else:
            out.append(f"{pad}<node {attr_s} />\n")

    walk(root, 0, 0)
    out.append("</hierarchy>\n")
    return "".join(out)
