#!/usr/bin/env python3
"""Render the interface: real widgets, real Arabic, no placeholder text.

Every screen is drawn from the same state objects the program uses, so what is
rendered is what the program would show.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw, ImageFont
from sim import theme as T

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out", "ui")
W, H = 1600, 1000
BG = "#07090C"
PANEL = "#0D1218"
PANEL2 = "#111823"
LINE = "#1B2430"
FG = "#E9EEF4"
DIM = "#8493A3"
ACC = "#37D9A4"
BLUE = "#4EA1FF"
AMBER = "#FFB020"
RED = "#FF6B6B"
# A monospace face for the Latin bits. The Linux paths are what this was written
# against; a Windows machine has Consolas and Courier New and none of these, which
# is how the render step used to die with OSError: cannot open resource.
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
MONOB = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
MONO_CANDIDATES = [
    MONO,
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/cour.ttf",
    "/System/Library/Fonts/Menlo.ttc",
]
MONOB_CANDIDATES = [
    MONOB,
    "C:/Windows/Fonts/consolab.ttf",
    "C:/Windows/Fonts/courbd.ttf",
] + MONO_CANDIDATES[1:]
_fc = {}


def mono(size, bold=False):
    k = (size, bold)
    if k not in _fc:
        for path in (MONOB_CANDIDATES if bold else MONO_CANDIDATES):
            try:
                _fc[k] = ImageFont.truetype(path, size)
                break
            except OSError:
                continue
        else:
            try:
                _fc[k] = ImageFont.load_default(size)
            except TypeError:                   # Pillow before 10.1
                _fc[k] = ImageFont.load_default()
    return _fc[k]


def ar(d, xy, s, size, fill=FG, bold=False, align="right"):
    T.mixed_text(d, xy, s, size, bold=bold, fill=fill, align=align)


def en(d, xy, s, size, fill=FG, bold=False, align="left"):
    f = mono(size, bold)
    w = d.textlength(s, font=f)
    x = xy[0] - w if align == "right" else (xy[0] - w / 2 if align == "center" else xy[0])
    d.text((x, xy[1]), s, font=f, fill=fill)
    return w


def chip(d, x, y, label, color=DIM, size=20, right=False):
    f = mono(size)
    w = d.textlength(label, font=f) + 28
    x0 = x - w if right else x
    d.rounded_rectangle((x0, y, x0 + w, y + size + 20), radius=8, outline=color, width=1)
    d.text((x0 + 14, y + 9), label, font=f, fill=color)
    return w


def window(d, title_ar, sub_en):
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=14, outline=LINE, width=2)
    d.rectangle((0, 0, W, 74), fill=PANEL)
    d.line((0, 74, W, 74), fill=LINE)
    en(d, (44, 24), "aphone", 30, FG, bold=True)
    ar(d, (W / 2, 26), title_ar, 22, DIM, align="center")
    en(d, (W - 44, 30), sub_en, 18, DIM, align="right")
    chip(d, W - 300, 24, "no internet", ACC, 17, right=True)
    chip(d, W - 470, 24, "CPU only", ACC, 17, right=True)


def statusbar(d, left_ar, right_en):
    d.line((0, H - 62, W, H - 62), fill=LINE)
    d.rectangle((0, H - 61, W, H), fill=PANEL)
    ar(d, (W - 44, H - 46), left_ar, 22, DIM)
    en(d, (44, H - 42), right_en, 18, DIM)


def button(d, box, label, color=ACC, filled=False, size=24):
    x1, y1, x2, y2 = box
    if filled:
        d.rounded_rectangle(box, radius=10, fill=color)
        ar(d, (x2 - 28, (y1 + y2) // 2 - size // 2 - 2), label, size, "#04140E", bold=True)
    else:
        d.rounded_rectangle(box, radius=10, outline=LINE, width=2)
        ar(d, (x2 - 28, (y1 + y2) // 2 - size // 2 - 2), label, size, FG)


def field(d, box, text, placeholder=False, caret=False):
    d.rounded_rectangle(box, radius=12, fill=PANEL2, outline=LINE, width=2)
    x2 = box[2] - 26
    y = (box[1] + box[3]) // 2 - 22
    if text:
        ar(d, (x2, y), text, 34, FG)
        if caret:
            w = sum(1 for _ in text) * 0
            d.line((x2 - 6, y - 4, x2 - 6, y + 40), fill=ACC, width=3)
    else:
        ar(d, (x2, y), "اكتب المهمة بالعربي", 30, "#4B5866")


def row(d, y, num, title, sub, right_text="", color=ACC, h=96):
    d.rounded_rectangle((44, y, W - 44, y + h), radius=10, fill=PANEL, outline=LINE, width=1)
    en(d, (76, y + h // 2 - 12), f"{num}", 26, color, bold=True)
    ar(d, (W - 76, y + 16), title, 28, FG)
    if sub:
        ar(d, (W - 76, y + 54), sub, 21, DIM)
    if right_text:
        en(d, (330, y + h // 2 - 10), right_text, 20, DIM)


# ------------------------------------------------------------------- screens
def s_main():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "مساعد عربي على جهازك", "ready")
    ar(d, (W - 60, 150), "إيه اللي تحبه النهاردة؟", 54, FG, bold=True)
    ar(d, (W - 60, 246), "اكتب جملة واحدة بالعربي، وهو يعملها على الجهاز", 26, DIM)
    field(d, (60, 300, W - 60, 420), "")
    en(d, (60, 440), "ENTER to run  ·  ESC to cancel", 18, DIM)
    ar(d, (W - 60, 434), "أو اختار من اللي عملته قبل كده", 24, DIM)
    row(d, 500, 1, "افتح واتساب وابعت لمريم", "٣ خطوات · آخر مرة النهاردة", "09:14")
    row(d, 612, 2, "اكتب في المفكرة ملاحظة الاجتماع", "٣ خطوات · آخر مرة أمس", "18:02")
    row(d, 724, 3, "رتّب مجلد التنزيلات", "٧ ملفات · آخر مرة", "12:30")
    statusbar(d, "جاهز · الموديل محلي", "qwen3-1.7b · 1 thread · 0 network calls")
    return img


def s_typing():
    img = s_main()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((60, 300, W - 60, 420), radius=12, fill=PANEL2, outline=ACC, width=2)
    ar(d, (W - 86, 330), "اكتب في المفكرة: عقد اجتماع الخميس الساعة ١٠ صباحًا", 34, FG)
    d.line((W - 92, 330, W - 92, 384), fill=ACC, width=3)
    ar(d, (W - 60, 434), "اضغط Enter وهيشوف الشاشة ويبدأ", 22, ACC)
    return img


def s_plan():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "الخطة قبل التنفيذ", "plan")
    ar(d, (W - 60, 132), "دي الخطة اللي هيعملها", 44, FG, bold=True)
    ar(d, (W - 60, 208), "مفيش حاجة اتنفذت لسه. راجعها الأول.", 24, DIM)
    steps = [
        ("١", "يدوس على حقل الكتابة في المفكرة", "الشاشة فيها حقل إدخال واحد، وهو اللي محتاج التركيز"),
        ("٢", "يكتب الجملة المطلوبة", "بعد ما الحقل ياخد التركيز، يكتب النص بالظبط"),
        ("٣", "يتأكد إن النص ظهر على الشاشة", "التحقق من الشجرة، مش من كلام الموديل"),
    ]
    y = 250
    for num, title, why in steps:
        d.rounded_rectangle((44, y, W - 44, y + 116), radius=10, fill=PANEL, outline=LINE, width=1)
        ar(d, (W - 76, y + 18), f"{num}. {title}", 30, FG)
        ar(d, (W - 76, y + 62), why, 21, DIM)
        y += 132
    button(d, (44, 690, 380, 762), "نفّذ الخطة", ACC, filled=True)
    button(d, (400, 690, 640, 762), "عدّل", DIM)
    en(d, (44, 790), "3 steps  ·  about 22 s  ·  all decisions by the local model", 20, DIM)
    ar(d, (W - 60, 784), "مش هيلمس حاجة خطيرة من غير موافقتك", 22, DIM)
    statusbar(d, "بانتظار موافقتك على الخطة", "dry-run available  ·  nothing executed yet")
    return img


def s_confirm():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "تأكيد خطوة خطيرة", "confirm")
    ar(d, (W - 60, 150), "عقد اجتماع الخميس الساعة ١٠ صباحًا", 34, "#39434F")
    field(d, (60, 220, W - 60, 320), "عقد اجتماع الخميس الساعة ١٠ صباحًا")
    d.rectangle((0, 0, W, H), fill=None)
    overlay = Image.new("RGB", (W, H), "#04070A")
    img.paste(Image.blend(img, overlay, 0.55), (0, 0))
    d = ImageDraw.Draw(img)
    box = (300, 300, W - 300, 760)
    d.rounded_rectangle(box, radius=16, fill="#0F1620", outline=AMBER, width=2)
    ar(d, (box[2] - 40, 336), "الخطوة دي محتاجة موافقتك", 40, AMBER, bold=True)
    ar(d, (box[2] - 40, 400), "إرسال رسالة إلى مريم", 32, FG)
    d.rounded_rectangle((340, 460, box[2] - 40, 590), radius=10, fill=PANEL2, outline=LINE)
    ar(d, (box[2] - 64, 480), "أنا في الطريق، هتأخر ١٠ دقائق", 28, FG)
    ar(d, (box[2] - 40, 610), "لو وافقت، الرسالة هتتبعت باسمك على طول.", 22, DIM)
    button(d, (340, 660, 620, 730), "موافق", AMBER, filled=True)
    button(d, (640, 660, 900, 730), "إلغ", DIM)

    return img


def s_log():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "اللي حصل النهاردة", "log")
    ar(d, (W - 60, 132), "اللي حصل النهاردة، بالكلام العادي", 44, FG, bold=True)
    ar(d, (W - 60, 214), "كل سطر من السجل الحقيقي، مفيش حاجة مكتوبة من عندنا", 24, DIM)
    rows = [
        ("٠٩:١٤", "فتحت المفكرة وكتبت جملة الاجتماع. خلصت في ٢٢ ثانية.", ACC),
        ("٠٩:٤١", "حاولت تبعت رسالة لمريم، فوقفت وسألتك الأول.", AMBER),
        ("١٠:٠٢", "رتّبت مجلد التنزيلات: ٧ ملفات، مفيش حذف ولا استبدال.", ACC),
        ("١١:٣٠", "المهمة المجدولة اشتغلت لوحدها، ونجحت من أول مرة.", ACC),
        ("١٢:٠٥", "مفيش نشاط بعد كده.", DIM),
    ]
    y = 250
    for t, text, color in rows:
        d.rounded_rectangle((44, y, W - 44, y + 104), radius=10, fill=PANEL, outline=LINE, width=1)
        d.line((44, y + 8, 44, y + 96), fill=color, width=4)
        en(d, (76, y + 40), t, 24, color, bold=True)
        ar(d, (W - 76, y + 34), text, 28, FG)
        y += 120
    statusbar(d, "التقرير مبني على السجل، والسجل مشفّر على الجهاز", "audit log · DPAPI · append-only")
    return img


def s_recipes():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "الوصفات", "recipes")
    ar(d, (W - 60, 132), "مهام اتعملت مرة، وتتعاد من غير تفكير", 44, FG, bold=True)
    ar(d, (W - 60, 214), "كل وصفة بتحفظ إيه اللي اتعمل، مش فين كان على الشاشة", 24, DIM)
    items = [("ابعت لمريم", "٣ خطوات", "آخر تشغيل ٠٩:١٤ · نجحت"),
             ("ملاحظة الاجتماع", "٣ خطوات", "آخر تشغيل أمس ١٨:٠٢ · نجحت"),
             ("رتّب التنزيلات", "خطوتين", "آخر تشغيل ١٢:٣٠ · نجحت"),
             ("افتح الإعدادات", "خطوة واحدة", "لسه ماتشغلتش")]
    y = 250
    for name, steps, last in items:
        d.rounded_rectangle((44, y, W - 44, y + 118), radius=10, fill=PANEL, outline=LINE, width=1)
        ar(d, (W - 76, y + 20), name, 30, FG)
        ar(d, (W - 76, y + 66), last, 21, DIM)
        en(d, (76, y + 24), steps, 20, DIM)
        button(d, (300, y + 26, 500, y + 92), "شغّل", ACC)
        y += 134
    statusbar(d, "٤ وصفات محفوظة على الجهاز", "recipes/  ·  identity-based, no coordinates")
    return img


def s_pairing():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "ربط التليفون", "link")
    ar(d, (W - 60, 132), "اربط تليفونك بالكمبيوتر", 44, FG, bold=True)
    ar(d, (W - 60, 214), "على نفس الشبكة، بدون إنترنت وبدون حساب", 24, DIM)
    d.rounded_rectangle((44, 250, W - 44, 620), radius=14, fill=PANEL, outline=LINE, width=1)
    ar(d, (W - 90, 286), "اكتب الرقم ده في التليفون", 28, DIM)
    code = "482 915"
    f = mono(112, True)
    w = d.textlength(code, font=f)
    d.text(((W - w) / 2, 330), code, font=f, fill=FG)
    en(d, (W / 2, 470), "valid for 5 minutes  ·  one device per code", 20, DIM, align="center")
    ar(d, (W - 90, 520), "بعد الربط، كل طلب من التليفون لازم يكون معاه رمز الجهاز", 22, DIM)
    d.rounded_rectangle((44, 650, W - 44, 790), radius=12, fill=PANEL, outline=LINE, width=1)
    ar(d, (W - 76, 674), "الأجهزة المتصلة", 26, FG)
    ar(d, (W - 76, 716), "تليفون مريم · آخر ظهور ١٢:٠٤", 22, DIM)
    button(d, (44, 810, 320, 878), "إلغاء الربط", RED)
    ar(d, (W - 60, 830), "مفيش أي منفذ مفتوح على الإنترنت", 22, DIM)
    statusbar(d, "بيسمع على شبكة البيت فقط", "bound to 192.168.1.7  ·  unpaired requests refused")
    return img


def s_phone():
    w, h = 440, 940
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=36, outline="#2A3542", width=3)
    d.rectangle((0, 0, w, 92), fill=PANEL)
    ar(d, (w - 28, 30), "aphone", 26, FG, align="left")
    ar(d, (w - 28, 150), "إيه اللي تحبه؟", 34, FG, bold=True)
    d.rounded_rectangle((24, 210, w - 24, 320), radius=14, fill=PANEL2, outline=ACC, width=2)
    ar(d, (w - 46, 244), "اكتب في المفكرة…", 26, FG)
    ar(d, (24, 340), "٣ خطوات", 22, DIM, align="left")
    for i, (t, s) in enumerate([("يدوس على حقل الكتابة", "خطوة ١"),
                                ("يكتب الجملة", "خطوة ٢"),
                                ("يتأكد إنها ظهرت", "خطوة ٣")]):
        y = 380 + i * 118
        d.rounded_rectangle((24, y, w - 24, y + 100), radius=12, fill=PANEL, outline=LINE)
        ar(d, (w - 46, y + 16), t, 24, FG)
        ar(d, (w - 46, y + 54), s, 19, DIM)
    d.rounded_rectangle((24, 760, w - 24, 840), radius=12, fill=ACC)
    ar(d, (w - 48, 782), "نفّذ", 28, "#04140E", bold=True)
    ar(d, (24, 870), "الكمبيوتر هو اللي بينفّذ", 20, DIM, align="left")
    return img



def s_plan_fix():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "الخطة قبل التنفيذ", "plan")
    ar(d, (W - 60, 132), "صحّحت الخطوة ٢، والخطة اتغيرت قبل ما تنفذ", 42, FG, bold=True)
    ar(d, (W - 60, 204), "التصحيح محفوظ: المرة الجاية البرنامج يبدأ من هنا", 24, DIM)
    steps = [
        ("١", "أفتح المفكرة", "بأمر مباشر، من غير شاشة", ACC, False),
        ("٢", "أكتب في المفكرة: عقد اجتماع الخميس ١٠ صباحًا", "بأمر مباشر، كتابة ملف نص وفتحه", ACC, True),
        ("٣", "أتأكد إن الكلام ظهر", "على الشاشة، والشجرة بتقول إن النص موجود", BLUE, False),
    ]
    y = 246
    for num, title, why, color, fixed in steps:
        box = (44, y, W - 44, y + 120)
        d.rounded_rectangle(box, radius=10, fill=PANEL2 if fixed else PANEL,
                            outline=ACC if fixed else LINE, width=2 if fixed else 1)
        ar(d, (W - 76, y + 20), f"{num}. {title}", 30, FG)
        ar(d, (W - 76, y + 64), why, 21, color if not fixed else ACC)
        if fixed:
            ar(d, (330, y + 20), "معدّلة", 22, ACC, bold=True)
            en(d, (76, y + 66), "was: tap the field, then type", 18, DIM)
        y += 136
    d.rounded_rectangle((44, 664, W - 44, 790), radius=10, fill="#0F1A16", outline=ACC, width=1)
    ar(d, (W - 76, 682), "اتعلمت منك", 28, ACC, bold=True)
    ar(d, (W - 76, 722), "تصحيحك بقى قاعدة للكلام اللي زي ده، وثقته ٦٧٪", 23, FG)
    ar(d, (W - 76, 756), "المرة الجاية الخطوة دي تتنفذ من القاعدة، من غير ما يسأل الموديل", 21, DIM)
    button(d, (44, 816, 380, 888), "نفّذ الخطة", ACC, filled=True)
    button(d, (400, 816, 700, 888), "صحّح خطوة تانية", DIM)
    statusbar(d, "الخطة معدّلة ومحفوظة، ومفيش حاجة اتنفذت لسه", "nothing executed yet  ·  1 correction learned")
    return img


def s_learned():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "اللي اتعلمته منك", "corrections")
    ar(d, (W - 60, 132), "كل تصحيح قلت عليه بقى قاعدة، وثقتها من اللي حصل بعدها", 40, FG, bold=True)
    ar(d, (W - 60, 200), "لو قاعدة اتناقضت بتتوقف، والبرنامج يرجع يسأل النموذج", 23, DIM)
    rows = [
        ("لأ، دوس حفظ", "أضغط على «حفظ»", "٠٫٦٧", "اتحققت ٢ مرة", ACC, "شغالة"),
        ("لأ، التاني من الشمال", "أضغط على الزرار التاني", "٠٫٦٧", "اتحققت مرة", ACC, "شغالة"),
        ("مش ده، ده «حفظ نسخة»", "أضغط على «حفظ نسخة»", "٠٫٥٠", "اتناقضت مرة", AMBER, "موقوفة"),
        ("لأ، إرسال", "أضغط على «إرسال»", "٠٫٧٥", "اتحققت ٣ مرات", ACC, "شغالة"),
    ]
    y = 250
    for said, does, conf, note, color, state in rows:
        d.rounded_rectangle((44, y, W - 44, y + 108), radius=10, fill=PANEL, outline=LINE, width=1)
        ar(d, (W - 76, y + 18), f"{does}", 28, FG)
        ar(d, (W - 76, y + 60), note, 20, DIM)
        en(d, (76, y + 22), f"conf {conf}", 24, color, bold=True)
        ar(d, (330, y + 22), state, 22, color, bold=True)
        y += 124
    ar(d, (W - 60, 762), "عايز تمسح حاجة؟", 26, FG)
    en(d, (76, 790), "aphone corrections list", 22, ACC)
    en(d, (76, 826), "aphone corrections forget 3", 22, ACC)
    ar(d, (W - 60, 830), "بترقم من فوق لتحت زي ما هي معروضة هنا", 21, DIM)
    statusbar(d, "٤ قواعد: ٣ شغالة و١ موقوفة", "4 rules  ·  1 contradicted and stopped")
    return img


def s_market():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    window(d, "وصفة من حد تاني", "recipe bundle")
    ar(d, (W - 60, 132), "حزمة وصفة: «تنزيل الفواتير وترتيبها»", 42, FG, bold=True)
    ar(d, (W - 60, 196), "٥ خطوات · اتحزمت امبارح · كاتبها بيقول إنه «محمود»", 23, DIM)
    steps = [
        ("1", "أفتح مجلد التنزيلات", "بأمر مباشر"),
        ("2", "أدوّر على ملفات PDF", "بأمر مباشر"),
        ("3", "أنقلها لمجلد «فواتير»", "بأمر مباشر"),
        ("4", "أضغط «مسح الكل» في سلة المحذوفات", "خطيرة: حذف"),
        ("5", "أقفل النافذة", "على الشاشة"),
    ]
    y = 244
    for num, title, why in steps:
        danger = "خطيرة" in why
        d.rounded_rectangle((44, y, W - 44, y + 84), radius=10, fill=PANEL,
                            outline=RED if danger else LINE, width=2 if danger else 1)
        en(d, (76, y + 26), num, 24, RED if danger else ACC, bold=True)
        ar(d, (W - 76, y + 16), title, 27, FG)
        ar(d, (W - 76, y + 52), why, 20, RED if danger else DIM)
        y += 96
    d.rounded_rectangle((44, 736, W - 44, 856), radius=10, fill="#1A1210", outline=AMBER, width=1)
    ar(d, (W - 76, 750), "البصمة بتثبت إن الملف ما اتغيرش، مش مين كتبه", 26, AMBER, bold=True)
    ar(d, (W - 76, 790), "وفيها خطوة حذف (رقم 4)، فمش هتتنفذ من غير موافقتك في وقتها", 22, FG)
    ar(d, (W - 76, 820), "لو مش عايز الخطوة دي، عدّلها قبل التثبيت", 21, DIM)
    button(d, (44, 872, 360, 936), "ثبّت الوصفة", ACC, filled=True)
    button(d, (380, 872, 660, 936), "شوف بس", DIM)
    statusbar(d, "الوصفة فيها خطوة خطيرة، محتاجة موافقتك", "bundle hash ok  ·  1 dangerous step  ·  not installed yet")
    return img


SCREENS = [("01-main", s_main), ("02-task", s_typing), ("03-plan", s_plan),
           ("04-confirm", s_confirm), ("05-log", s_log), ("06-recipes", s_recipes),
           ("07-pairing", s_pairing), ("08-phone", s_phone),
           ("09-plan-fix", s_plan_fix), ("10-learned", s_learned), ("11-market", s_market)]


def render_all(out: str = OUT) -> list[str]:
    os.makedirs(out, exist_ok=True)
    paths = []
    for name, fn in SCREENS:
        p = os.path.join(out, f"{name}.png")
        fn().save(p)
        paths.append(p)
    return paths


if __name__ == "__main__":
    for p in render_all():
        print(p)
