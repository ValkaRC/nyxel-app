"""Cheap geometric facts about a screen that help a small model.

These are observations about layout, not decisions. The model still chooses
what to tap; we only tell it what a person would notice at a glance, such as
"a dialog is covering the app".
"""
from __future__ import annotations

from .schema import Element, Screen

# Words that usually mean "this button closes something".
DISMISS_WORDS = (
    "تخطي", "ليس الآن", "لاحقا", "لاحقاً", "إلغاء", "الغاء", "موافق", "حسنا",
    "حسناً", "سماح", "السماح", "رفض", "لا", "إغلاق", "اغلاق", "تم",
    "Skip", "Later", "Cancel", "OK", "Allow", "Deny", "Close", "Not now",
)


# A menu bar, toolbar, tab strip or status bar is laid out exactly like a pair
# of dialog buttons. Without this filter every Windows menu looks like a modal.
_CHROME = ("menu", "toolbar", "tab", "ribbon", "statusbar", "address", "titlebar", "pane")


def _is_chrome(e: Element, screen: Screen) -> bool:
    cls = (e.class_name or "").lower()
    if any(word in cls for word in _CHROME):
        return True
    if e.bounds and screen.height and e.bounds.y2 < screen.height * 0.12:
        return True
    return False


def _small_buttons(screen: Screen) -> list[Element]:
    out = []
    for e in screen.elements:
        if not e.clickable or not e.bounds or _is_chrome(e, screen):
            continue
        b = e.bounds
        # dialog buttons are wide and short; app icons are square
        if b.height <= 170 and b.width <= 460 and b.width / max(1, b.height) >= 1.9:
            out.append(e)
    return out


def detect_dialog(screen: Screen) -> list[Element]:
    """Two or more short buttons side by side, in the same horizontal band.

    A dialog floats: it is not pinned to the bottom edge of the window. A row of
    buttons at the very bottom is an action bar, and reading it as a dialog hides
    the whole app behind it, so that case is excluded here.
    """
    btns = _small_buttons(screen)
    groups: list[list[Element]] = []
    for i, a in enumerate(btns):
        band = [a]
        for b in btns[i + 1:]:
            ay, by = a.bounds.center[1], b.bounds.center[1]
            if abs(ay - by) < 90 and (a.bounds.x2 <= b.bounds.x1 or b.bounds.x2 <= a.bounds.x1):
                band.append(b)
        if len(band) >= 2:
            band_y = band[0].bounds.center[1]
            if screen.height and band_y > 0.92 * screen.height:
                continue          # an action bar along the bottom, not a dialog
            groups.append(band)
    if not groups:
        return []
    best = max(groups, key=len)
    return best


def stage(screen: Screen) -> str:
    """Where the user is, judged only from what the screen shows."""
    if detect_dialog(screen):
        return "a dialog is covering the app"
    if "launcher" in (screen.package or ""):
        return "the phone home screen; no app is open"
    typed = [e for e in screen.elements if e.editable and e.text.strip()]
    empty = [e for e in screen.elements if e.editable and not e.text.strip()]
    send = [e for e in screen.elements if "send" in (e.resource_id or "")]
    if typed and send:
        return "a message is written in the field and a send button is showing"
    if empty and not typed:
        return "a text field is open and empty"
    return "an app is open"


def modal_view(screen: Screen) -> tuple[list, str]:
    """When a dialog is up, only its own window is interactive.

    Android reports the focused window; the app behind a modal cannot receive
    taps, so we show the model the dialog, not a wall of dead buttons.
    Dialog content never spans the full width, which is how we tell it apart
    from list rows sitting behind the card.
    """
    dlg = detect_dialog(screen)
    if not dlg:
        return screen.elements, ""
    ys = [e.bounds.y1 for e in dlg] + [e.bounds.y2 for e in dlg]
    top, bottom = min(ys) - 460, max(ys) + 50
    max_w = screen.width * 0.85 if screen.width else 918
    keep = []
    for e in screen.elements:
        b = e.bounds
        if not b or b.width > max_w:
            continue
        cy = b.center[1]
        if top <= cy <= bottom:
            keep.append(e)
    note = ("A dialog window is on top. Only the elements below can receive taps; "
            "the app behind it is not interactive until the dialog is closed.")
    return keep, note


def hint(screen: Screen) -> str:
    """Short observed facts about the screen. Never a decision."""
    dlg = detect_dialog(screen)
    if dlg:
        labels = ", ".join(f'[{e.idx}] "{e.label}"' for e in dlg[:4])
        return (f"A dialog is covering the app. While it is open only these buttons respond: {labels}.")
    facts = []
    pkg = screen.package or ""
    if "launcher" in pkg:
        facts.append("You are on the phone home screen. No app is open yet.")
    for e in screen.elements:
        if e.editable and e.focused:
            facts.append(f"A text field is focused at [{e.idx}].")
            break
    for e in screen.elements:
        if e.editable and not e.focused:
            facts.append(f"There is a text field at [{e.idx}] but it is not focused yet.")
            break
    return " ".join(facts[:2])
