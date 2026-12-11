"""The certificate: a per-version error bound that a stranger can recompute.

The honest limit, first, because everything below depends on it: **every bound here is
agreement between the action and the verifier, not correctness.** Our verifier is a
deterministic assertion about app state (the screen itself), not a model judging its own
work, and that is the only reason the number means anything. If the verifier ever
becomes a model judgement, this file is worthless.

Three rules the certificate enforces, all of them from the guarantee memo:

1. **Per version, no inheritance.** The version is a hash of the weights, the map
   version, the verifier build and the drill sampler. A build with no steps behind it
   reports `unbounded`, and that is a legal, printable state - not the last number
   we saw.
2. **The bound is anytime-valid** (Ville, Beta(1,1) mixture), because the gate runs
   forever and a fixed-sample bound would be a claim about a stopping time we never
   chose. At 95%: 158 clean steps support 5% per action, 300 support 2.9%, 984
   support 1%.
3. **It prints what would otherwise flatter it**: the abstention rate beside the error
   rate (refusing everything gives a perfect error rate), the task-level figure beside
   the per-step one (5% per step compounds to about 40% over ten steps), and an
   explicit list of what is not covered.

The loop-level ACI in `aci.py` is a different number and never stands in for this one:
ACI says the running system is still tracking, this says what one build does.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from .aci import upper_bound

VERSION_FIELDS = ("weights", "map", "verifier", "drill")


def version_key(weights: str = "", map_version: str = "", verifier: str = "",
                drill: str = "") -> str:
    """A hash of the four things that make this build what it is."""
    raw = "|".join(f"{k}={v}" for k, v in
                   (("weights", weights), ("map", map_version),
                    ("verifier", verifier), ("drill", drill)))
    return "v-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def verifier_build() -> str:
    """A hash of the verifier's own source: a changed verifier is a different build."""
    try:
        with open(os.path.join(os.path.dirname(__file__), "verify.py"), "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:12]
    except OSError:
        return ""


def current_version(model: str = "", graph=None, drill: str = "") -> str:
    """The version key for the build that is running right now.

    `drill` is the frozen stream's hash. It defaults to the stream this build ships, so
    changing the sampler changes the version and no certificate carries over.
    """
    if not drill:
        from .drill import DEFAULT as _default_stream
        drill = _default_stream.hash()
    map_version = str(getattr(graph, "version", "") or "")
    return version_key(weights=os.path.basename(model or ""), map_version=map_version,
                       verifier=verifier_build(), drill=drill)


def _rows(store, version: str) -> list[dict]:
    """The executed, verified steps that belong to this version, from the log alone."""
    out: list[dict] = []
    try:
        rows = store.db.execute("SELECT id, ts, extra FROM events WHERE extra LIKE '%version%'")
    except Exception:
        return out
    for r in rows:
        try:
            extra = json.loads(r["extra"])
        except (ValueError, TypeError):
            continue
        if str(extra.get("version") or "") != version:
            continue
        if "expect" not in extra:
            continue
        out.append({"id": r["id"], "ts": r["ts"], "expect": extra.get("expect", ""),
                    "actual": extra.get("actual", ""), "kind": extra.get("kind", ""),
                    "asked": bool(extra.get("asked"))})
    return out


def digest(rows: list[dict]) -> str:
    h = hashlib.sha256()
    for r in sorted(rows, key=lambda x: x["id"]):
        h.update(f"{r['id']}:{r['expect']}:{r['actual']}".encode("utf-8"))
    return h.hexdigest()[:16]


def certify(store, version: str, target: float = 0.05, delta: float = 0.05,
            horizon: int = 10, stream: str | None = None,
            stream_stats: dict | None = None) -> dict:
    """The certificate object, computed from the rows and nothing else."""
    rows = _rows(store, version)
    steps = len(rows)
    errors = sum(1 for r in rows if r["actual"] != r["expect"])
    asked = sum(1 for r in rows if r["asked"])
    bound = upper_bound(errors, steps, delta) if steps else None
    certified = bound is not None and bound <= target
    per_step = (errors / steps) if steps else None
    # the task figure, because a per-action bound is not a task bound
    task = (1.0 - (1.0 - per_step) ** horizon) if per_step is not None else None
    return {
        "cert_id": f"c-{time.strftime('%Y-%m-%d-%H%M')}-{digest(rows)}",
        "version": version,
        "n_executed": steps,
        "n_error": errors,
        "bound": None if bound is None else round(bound, 4),
        "target": target,
        "delta": delta,
        "status": "CERTIFIED" if certified else "unbounded",
        "needed": _needed(target, delta, errors),
        "abstention": (round(asked / steps, 4) if steps else None),
        "per_step_error": None if per_step is None else round(per_step, 4),
        "task_error_horizon": {"steps": horizon,
                               "rate": None if task is None else round(task, 4)},
        "not_covered": ["screens outside the frozen drill stream",
                        "the verifier's own error rate",
                        f"tasks longer than {horizon} steps",
                        "the loop-level ACI, which is a different number"]
                       + ([f"drills the map could not serve: "
                           f"{float(stream_stats.get('skip_rate') or 0.0):.1%} of draws"]
                          if stream_stats else []),
        "stream": stream,
        "stream_stats": stream_stats,
        "log_digest": digest(rows),
    }


def pair(cert: dict, loop: dict | None = None) -> dict:
    """The two numbers in one object, and the rule that neither replaces the other.

    A certificate answers "what does this build do?" and is per version. The loop ACI
    answers "is the running system still tracking?" and resets with every mistake. The
    memo is explicit that one must never stand in for the other, so they travel
    together: printing the certificate alone invites reading it as the live guarantee,
    and printing the ACI alone invites reading it as a property of the build.
    """
    return {
        "certificate": {"version": cert.get("version"), "bound": cert.get("bound"),
                        "status": cert.get("status"), "n_executed": cert.get("n_executed"),
                        "target": cert.get("target")},
        "loop_aci": loop,
        "loop_recorded": loop is not None,
        "interchangeable": False,
    }


def render_pair(p: dict) -> list[str]:
    """The lines a person reads: both numbers, labelled, never one without the other."""
    c = p.get("certificate") or {}
    out = [f"الشهادة (النسخة {c.get('version')}): "
           + (f"unbounded · {c.get('n_executed')} خطوة" if c.get("bound") is None
              else f"{c['bound']:.1%} لكل خطوة على {c.get('n_executed')} خطوة")]
    loop = p.get("loop_aci")
    if not p.get("loop_recorded") or not isinstance(loop, dict):
        out.append("ACI الحلقة: مش مسجّل في السجل ده — وده مش معناه إن الشهادة بتغطيه")
    else:
        out.append(f"ACI الحلقة: alpha {loop.get('alpha')} · حد {loop.get('bound')} · "
                   f"{loop.get('steps')} قرار · "
                   + ("ماسك" if loop.get("calibrated") else "مش ماسك"))
    out.append("الاتنين مش بديل لبعض: الشهادة للنسخة، والـ ACI للنظام اللي شغال")
    return out


def lower_bound(errors: int, steps: int, delta: float = 0.05) -> float | None:
    """The other side of the same anytime-valid argument, by duality.

    A lower bound on the error rate is an upper bound on the success rate read backwards:
    swap the roles of the two outcomes and subtract from one. Same mixture, same
    guarantee, no second theorem.
    """
    if steps <= 0:
        return None
    return 1.0 - upper_bound(steps - int(errors), steps, delta)


def adoption(new: dict, incumbent: dict, min_steps: int = 1800) -> dict:
    """Condition 3: adopt only if the new build's bound beats the incumbent's lower bound.

    The memo is blunt about the expected answer: most nights this fails, and
    "no adoption, indistinguishable" is a correct outcome rather than a bug. So the
    default is not to adopt, and every reason it declined is printed.
    """
    why: list[str] = []
    if not new or not incumbent:
        return {"adopt": False, "verdict": "no adoption, indistinguishable",
                "why": ["مفيش شهادتين أتحطوا جنب بعض"]}
    n_new, n_old = new.get("n_executed") or 0, incumbent.get("n_executed") or 0
    b_new = new.get("bound")
    b_old_low = lower_bound(incumbent.get("n_error") or 0, n_old,
                            float(incumbent.get("delta") or 0.05))
    if new.get("status") != "CERTIFIED":
        why.append("النسخة الجديدة مش متحققة (unbounded)")
    if b_new is None:
        why.append("مفيش حد أعلى للنسخة الجديدة")
    if b_old_low is None:
        why.append("مفيش حد أدنى للنسخة اللي شغالة")
    if n_new < min_steps:
        why.append(f"النسخة الجديدة عندها {n_new} خطوة، والتبديل محتاج {min_steps}")
    if new.get("stream") is None or new.get("stream") != incumbent.get("stream"):
        why.append("الشهادتين مش على نفس التيار (stream)")
    beats = (b_new is not None and b_old_low is not None and b_new < b_old_low)
    if not beats and b_new is not None and b_old_low is not None:
        why.append(f"الحد الأعلى الجديد {b_new:.4f} مش أقل من الحد الأدنى القديم "
                   f"{b_old_low:.4f}")
    ok = beats and not why
    return {"adopt": ok, "verdict": "adopt" if ok else "no adoption, indistinguishable",
            "new_upper": b_new, "incumbent_lower": None if b_old_low is None else round(b_old_low, 4),
            "steps": n_new, "min_steps": min_steps, "why": why}


def _needed(target: float, delta: float, errors: int) -> int | None:
    """How many clean steps a certificate at this target would need."""
    for n in range(max(1, errors + 1), 20000):
        if upper_bound(errors, n, delta) <= target:
            return n
    return None


def verify_certificate(store, cert: dict) -> dict:
    """Recompute the bound from the log rows alone, and say whether it matches."""
    version = cert.get("version", "")
    fresh = certify(store, version, target=float(cert.get("target", 0.05)),
                    delta=float(cert.get("delta", 0.05)),
                    horizon=int((cert.get("task_error_horizon") or {}).get("steps", 10)))
    same_bound = fresh["bound"] == cert.get("bound")
    same_digest = fresh["log_digest"] == cert.get("log_digest")
    return {"ok": same_bound and same_digest, "bound": fresh["bound"],
            "claimed": cert.get("bound"), "log_digest": fresh["log_digest"],
            "claimed_digest": cert.get("log_digest"),
            "why": ("الرقم اتحسب تاني من السجل وطلع زي ما هو" if same_bound and same_digest
                    else "الرقم اللي في الشهادة مش زي اللي السجل بيقوله")}
