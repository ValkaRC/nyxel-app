"""Two packages the recogniser imports and never uses in this app.

faster-whisper imports `av` to decode audio containers and `huggingface_hub` to download a
model by name. This app hands it samples it recorded itself, at 16 kHz, and a checkpoint
that is already a folder on disk, so neither is on any path it takes. Both are large: `av`
alone is 74 MB of ffmpeg codecs in the Windows build, and the hub's xet backend is another
10 MB.

So the frozen build leaves them out and puts these in their place: importing them succeeds,
and calling them raises, because a call would mean the assumption above is wrong. In a
source checkout where both are installed, this does nothing at all.
"""

from __future__ import annotations

import sys
import types

_WHY = ("this build carries no %s: the app passes 16 kHz samples and a local model folder, "
        "so the decoder and the downloader are not on any path it takes")


def _stub(name: str, attrs: dict) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__doc__ = _WHY % name

    def _missing(*_a, **_k):
        raise RuntimeError(_WHY % name)

    for attr in attrs:
        setattr(mod, attr, _missing)
    return mod


def install() -> list:
    """Register the stubs for whichever of the two is not installed. Returns their names."""
    made = []
    for name, attrs in (("av", ("open", "AudioFrame", "AudioResampler", "error")),
                        ("huggingface_hub", ("snapshot_download", "hf_hub_download"))):
        if name in sys.modules:
            continue
        try:
            __import__(name)
            continue
        except Exception:                            # noqa: BLE001
            pass
        sys.modules[name] = _stub(name, attrs)
        made.append(name)
    return made
