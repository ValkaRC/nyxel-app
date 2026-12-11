"""The small yes/no model, as a second check behind the echo rule.

It answers one question and only one: does this short answer sound like a yes or a no.
It never chooses the target of a confirmation, it never chooses between two options, and
it is never the only check: the echo rule has to have found the word the answer is acting
on before this model is asked anything.

Ten thousand parameters, so it runs on numpy alone: a log-mel front end and three small
convolutions, no onnxruntime in the download. `answers.npz` holds the weights exported from
the trained model, and `tools/check_answers_np.py` holds the comparison against the onnx
runtime it was exported from.
"""

from __future__ import annotations

import math
import os
import wave

# the thresholds the runner model was measured at (three-seed runner, T_YES 0.97, T_NO
# 0.60). They are a property of this model, not of the design: re-derive them on a dev
# slice at every retrain.
T_YES = 0.97
T_NO = 0.60

# The runner calibrated a temperature per fold (0.75 on the unseen-voice set, 0.5 on the
# unseen-clip set) and exported one model, so the deployed temperature is a choice that has
# not been settled. 0.75 is the conservative one: on the committed close-yes clip it scores
# 0.928 and is refused, where 0.5 scores 0.979 and is accepted. Refusing is the safe
# direction, so that is what ships until the operating point is decided.
TEMP = 0.75

SR = 16000
NFFT, HOP, NMEL = 256, 160, 40
CLIP = 41600                     # 2.6 s, what the model was trained on
MAXLEN = CLIP

_HERE = os.path.dirname(os.path.abspath(__file__))


def _model_dir() -> str:
    """Where the weights live, in the source tree and in the frozen build."""
    for cand in (os.path.join(_HERE, "models", "answers"),
                 os.path.join(os.path.dirname(_HERE), "speech", "answers")):
        if os.path.isfile(os.path.join(cand, "answers.npz")):
            return cand
    return ""


def available() -> bool:
    return bool(_model_dir())


# ------------------------------------------------------------------ audio in
def _read_wav(path: str):
    import numpy as np

    with wave.open(path) as w:
        rate, n, width = w.getframerate(), w.getnframes(), w.getsampwidth()
        raw = w.readframes(n)
    if width != 2:
        return None
    a = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if rate != SR:
        m = int(len(a) * SR / rate)
        idx = np.clip(np.arange(m) * rate / SR, 0, len(a) - 1)
        i0 = idx.astype(int)
        f = idx - i0
        a = a[i0] * (1 - f) + a[np.minimum(i0 + 1, len(a) - 1)] * f
    return a


def _mel_fb():
    import numpy as np

    def hz2mel(f):
        return 2595 * np.log10(1 + f / 700)

    def mel2hz(m):
        return 700 * (10 ** (m / 2595) - 1)

    m = np.linspace(hz2mel(60), hz2mel(7800), NMEL + 2)
    hz = mel2hz(m)
    bins = np.floor((NFFT + 1) * hz / SR).astype(int)
    fb = np.zeros((NMEL, NFFT // 2 + 1), np.float32)
    for i in range(NMEL):
        l, c, r = bins[i], bins[i + 1], bins[i + 2]
        c = max(c, l + 1)
        r = max(r, c + 1)
        for k in range(l, min(c, fb.shape[1])):
            fb[i, k] = (k - l) / (c - l)
        for k in range(c, min(r, fb.shape[1])):
            fb[i, k] = (r - k) / (r - c)
    return fb


_FB = None
_WIN = None


def logmel(audio):
    """The picture the model was trained on: 40 mel bands, mean and variance normalised."""
    global _FB, _WIN
    import numpy as np

    if _FB is None:
        _FB = _mel_fb()
        _WIN = np.hanning(NFFT).astype(np.float32)
    a = np.pad(audio, (0, max(0, MAXLEN - len(audio))))[:MAXLEN]
    n = 1 + (len(a) - NFFT) // HOP
    fr = np.lib.stride_tricks.sliding_window_view(a, NFFT)[::HOP][:n] * _WIN
    sp = np.abs(np.fft.rfft(fr, NFFT)) ** 2
    m = sp @ _FB.T
    L = np.log1p(m).T.astype(np.float32)
    L = L - L.mean(axis=1, keepdims=True)
    return L / (L.std() + 1e-5)


# ------------------------------------------------------------------ the network
def _conv2d(x, w, b, pad=1):
    """3x3 convolution, pad 1, done as one matrix multiply over gathered windows."""
    import numpy as np

    if w.ndim == 3:
        w = w[:, None, :, :]
    o, c, kh, kw = w.shape
    xp = np.pad(x, ((0, 0), (pad, pad), (pad, pad)))
    h, wd = x.shape[1], x.shape[2]
    cols = np.empty((c * kh * kw, h * wd), dtype=np.float32)
    i = 0
    for ci in range(c):
        for dy in range(kh):
            for dx in range(kw):
                cols[i] = xp[ci, dy:dy + h, dx:dx + wd].reshape(-1)
                i += 1
    out = w.reshape(o, -1) @ cols + b.reshape(-1, 1)
    return out.reshape(o, h, wd)


def _pool2(x):
    import numpy as np

    c, h, w = x.shape
    h2, w2 = h // 2, w // 2
    return x[:, :h2 * 2, :w2 * 2].reshape(c, h2, 2, w2, 2).max(axis=(2, 4))


def _softmax(z):
    top = max(z)
    e = [math.exp(v - top) for v in z]
    s = sum(e) or 1.0
    return [v / s for v in e]


class AnswerModel:
    """p(yes) for one answer clip. Built once, then cheap."""

    def __init__(self, model_dir: str = ""):
        import numpy as np

        self.model_dir = model_dir or _model_dir()
        if not self.model_dir:
            raise FileNotFoundError("answers model not found")
        self.w = {k: v.astype(np.float32) for k, v in
                  np.load(os.path.join(self.model_dir, "answers.npz")).items()}

    def logits(self, mel):
        import numpy as np

        w = self.w
        x = np.maximum(_conv2d(mel[None, :, :], w["c1.weight"], w["c1.bias"]), 0)
        x = _pool2(x)
        x = np.maximum(_conv2d(x, w["c2.weight"], w["c2.bias"]), 0)
        x = _pool2(x)
        x = np.maximum(_conv2d(x, w["c3.weight"], w["c3.bias"]), 0)
        var, mean = w["bn.running_var"], w["bn.running_mean"]
        x = ((x - mean[:, None, None]) / np.sqrt(var[:, None, None] + 1e-5)
             * w["bn.weight"][:, None, None] + w["bn.bias"][:, None, None])
        feat = np.concatenate([x.mean(axis=(1, 2)), np.max(x, axis=(1, 2))])
        return w["fc.weight"] @ feat + w["fc.bias"]

    def p_yes(self, path: str):
        audio = _read_wav(path)
        if audio is None or not len(audio):
            return None
        try:
            z = self.logits(logmel(audio)) / TEMP
            return float(_softmax([float(v) for v in z])[1])
        except Exception:                               # noqa: BLE001
            return None


def read(path: str):
    """p(yes) for one clip, or None when this build has no model."""
    try:
        return AnswerModel().p_yes(path)
    except Exception:                                   # noqa: BLE001
        return None
