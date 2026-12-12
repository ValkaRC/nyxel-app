"""What the console is allowed to say.

Windows does not render Arabic on its console: cmd writes the active code page, so UTF-8
Arabic arrives as mojibake, and the same mangling that turned the file names into
`ٱ-ٱ+ٱ+ٱ-ٱ` turns every Arabic line printed there into something he cannot read. The
window renders Arabic correctly, and so does the readme, and so does a UTF-8 file. The
console does not.

So the console speaks English and ASCII only. `say()` is the writer every console command
uses, and it is strict on purpose: a non-ASCII character is replaced and recorded, so a
leak shows up in the run's log as a named string instead of a garbled line on his screen.

Arabic belongs in the window (`aphone/ui.py`), in `packaging/README.txt`, and in the log
files. Not here.
"""
from __future__ import annotations

import sys

_LEAKS: list[str] = []


def ascii_only(text) -> str:
    """The same text with every non-ASCII character replaced by '?'."""
    out = []
    for ch in str(text):
        out.append(ch if ord(ch) < 128 else "?")
    return "".join(out)


def say(text="") -> str:
    """Write one line to the console, ASCII only. Returns what was written."""
    raw = "" if text is None else str(text)
    line = ascii_only(raw)
    if line != raw:
        _LEAKS.append(raw)
    sys.stdout.write(line + "\n")
    try:
        sys.stdout.flush()
    except Exception:
        pass
    return line


def leaks() -> list[str]:
    """The lines that had to be changed to reach the console, for the test and the log."""
    return list(_LEAKS)


def clear() -> None:
    _LEAKS.clear()


class _AsciiStream:
    """A stdout that cannot emit a byte the console will mangle.

    The rule is kept by writing English, not by this class: this is the net under the
    rule, so a line nobody translated reaches the console as '?' and lands in `leaks()`
    where the test sees it, instead of arriving on his screen as `ٱ-ٱ+ٱ+ٱ`.
    """

    def __init__(self, inner):
        self._inner = inner

    def write(self, text):
        raw = "" if text is None else str(text)
        line = ascii_only(raw)
        if line != raw:
            _LEAKS.append(raw)
        return self._inner.write(line)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def install_filter(stream=None):
    """Put the net on stdout. Idempotent, so calling it twice is harmless."""
    target = stream if stream is not None else sys.stdout
    if isinstance(target, _AsciiStream):
        return target
    wrapped = _AsciiStream(target)
    if stream is None:
        sys.stdout = wrapped
    return wrapped
