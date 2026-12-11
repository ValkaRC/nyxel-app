"""The gate: execute, ask, or refuse - with a guarantee that is calibrated or absent.

The rule this file exists to enforce: **an "execute" is a statistical claim, and a
claim without calibration is a lie.** So there are exactly two states.

- **Calibrated.** A controller has been fitted on held-out decisions with known
  outcomes, at a target risk and a confidence level, and it produced a threshold.
  Above the threshold: execute. Below it: ask. The threshold and the numbers behind
  it are in `state/gate.json`, and the decision quotes them.
- **Not calibrated.** No threshold exists, so nothing is executed on the gate's
  authority. Everything above the hard safety block is an "ask", and the reason says
  why there is no guarantee yet.

The controller is MAPIE's Learn-Then-Test `BinaryClassificationController`, not
something written here. LTT is the published method for exactly this problem (a
threshold with a finite-sample bound on the risk of the actions it lets through),
and a hand-rolled threshold search would be an unverified imitation of it. What this
module adds is the part MAPIE does not know about: where the labels come from (the
history's verified steps), what the score means (how often this action has worked
here before), and what to do when there is not enough data (ask, and say so).

The risk being controlled is the false discovery rate of executed actions: among the
steps the gate lets run, the share that turned out wrong.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

EXECUTE = "execute"
ASK = "ask"
REFUSE = "refuse"

DEFAULT_TARGET = 0.05          # at most 5% of executed steps may be wrong
DEFAULT_CONFIDENCE = 0.90
DEFAULT_MIN_SAMPLES = 200      # below this, no calibration is attempted at all


@dataclass
class Decision:
    verdict: str
    reason: str
    score: float | None = None
    threshold: float | None = None
    calibrated: bool = False

    def to_dict(self) -> dict:
        return {"verdict": self.verdict, "reason": self.reason,
                "score": None if self.score is None else round(self.score, 4),
                "threshold": self.threshold, "calibrated": self.calibrated}


@dataclass
class Calibration:
    target_level: float = DEFAULT_TARGET
    confidence_level: float = DEFAULT_CONFIDENCE
    threshold: float | None = None
    valid_thresholds: int = 0
    samples: int = 0
    at: float = 0.0
    method: str = ""
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.threshold is not None

    def to_dict(self) -> dict:
        return {"target_level": self.target_level, "confidence_level": self.confidence_level,
                "threshold": self.threshold, "valid_thresholds": self.valid_thresholds,
                "samples": self.samples, "at": self.at, "method": self.method,
                "note": self.note, "calibrated": self.ok}


def scores_and_labels(store, app: str = "") -> tuple[list[float], list[int]]:
    """The calibration set, from the history.

    Score: how often this action has worked in this app, before this moment -
    Laplace-smoothed so the first occurrence is not certainty. Label: whether the
    step was verified as landing. The score is computed in time order, so a row is
    never scored with knowledge of its own outcome.

    Only rows with a verification result are used. A row nobody checked is not
    evidence that the action worked, and counting it as one would calibrate the gate
    on optimism.
    """
    seen: dict[tuple[str, str], list[int]] = {}
    scores: list[float] = []
    labels: list[int] = []
    rows = store.db.execute(
        "SELECT app, action, verify_ok FROM events "
        "WHERE verify_ok IS NOT NULL AND action != '' "
        + ("AND app LIKE ? " if app else "") +
        "ORDER BY ts ASC", ((f"%{app}%",) if app else ()))
    for row in rows:
        key = (row["app"], row["action"])
        ok, n = seen.get(key, [0, 0])
        scores.append((ok + 1) / (n + 2))
        labels.append(1 if row["verify_ok"] else 0)
        seen[key] = [ok + (1 if row["verify_ok"] else 0), n + 1]
    return scores, labels


def _build_mapie(target_level: float, confidence_level: float):
    """The real controller. Imports live here so a machine without MAPIE still runs."""
    import numpy as np
    from mapie.risk_control import BinaryClassificationController, false_positive_rate

    def predict_function(X):
        return np.asarray(X, dtype=float).reshape(-1)

    return BinaryClassificationController(
        predict_function=predict_function,
        risk=false_positive_rate,
        target_level=target_level,
        confidence_level=confidence_level,
        list_predict_params=np.linspace(0.0, 0.99, 100),
    ), np


class RiskGate:
    def __init__(self, calibration: Calibration | None = None,
                 controller_factory=_build_mapie, path: str = "", group_gate=None):
        self.calibration = calibration or Calibration()
        self.controller_factory = controller_factory
        self.path = path
        self.controller = None
        # the loop-level ACI, per (app, action class). When it is present it decides,
        # because it is the one that keeps tracking as the system changes; the MAPIE
        # calibration stays as the fallback for a build that has no group record yet.
        self.group_gate = group_gate

    # ------------------------------------------------------------- state
    @property
    def calibrated(self) -> bool:
        return self.calibration.ok

    def observe(self, app: str, action_class: str, score: float, error: bool,
                reversible: bool | None = None) -> None:
        """One executed decision and whether it was wrong: what the loop ACI learns from."""
        if self.group_gate is not None:
            self.group_gate.observe(app, action_class, score, error, reversible)

    def status(self) -> dict:
        d = self.calibration.to_dict()
        if self.group_gate is not None:
            d["aci"] = self.group_gate.status()
        d["decides"] = ("execute above the threshold, ask below it" if self.calibrated
                        else "ask for everything: no calibrated threshold")
        return d

    # -------------------------------------------------------- calibration
    def calibrate(self, scores: list[float], labels: list[int]) -> Calibration:
        """Fit the threshold. Never invents one: if the data cannot support the target,
        that is the result, and it is reported."""
        n = len(scores)
        if n < DEFAULT_MIN_SAMPLES:
            self.calibration = Calibration(
                target_level=self.calibration.target_level,
                confidence_level=self.calibration.confidence_level,
                samples=n, at=time.time(), method="none",
                note=f"محتاج {DEFAULT_MIN_SAMPLES} قرار متحقق على الأقل، عندي {n}")
            return self.calibration
        try:
            controller, np = self.controller_factory(self.calibration.target_level,
                                                     self.calibration.confidence_level)
        except Exception as exc:
            self.calibration = Calibration(
                target_level=self.calibration.target_level,
                confidence_level=self.calibration.confidence_level,
                samples=n, at=time.time(), method="none",
                note=f"مفيش ضابط معايرة ({type(exc).__name__}: {exc})")
            return self.calibration
        X = np.asarray(scores, dtype=float).reshape(-1)
        y = np.asarray(labels, dtype=int).reshape(-1)
        controller.calibrate(X, y)
        threshold = getattr(controller, "best_predict_param", None)
        valid = getattr(controller, "valid_predict_params", None)
        count = 0 if valid is None else int(len(valid))
        self.controller = controller
        self.calibration = Calibration(
            target_level=self.calibration.target_level,
            confidence_level=self.calibration.confidence_level,
            threshold=(None if threshold is None else float(threshold)),
            valid_thresholds=count, samples=n, at=time.time(),
            method="mapie.risk_control.BinaryClassificationController (LTT, fpr)",
            note="" if threshold is not None else
                 "البيانات مش كفاية لضمان المستوى ده بثقة " + f"{self.calibration.confidence_level:.0%}")
        return self.calibration

    def calibrate_from_history(self, store, app: str = "") -> Calibration:
        scores, labels = scores_and_labels(store, app=app)
        return self.calibrate(scores, labels)

    # ------------------------------------------------------------ decide
    def decide(self, score: float | None, blocked: bool = False,
               blocked_why: str = "", app: str = "", action_class: str = "",
               grade: str = "", reversible: bool | None = None) -> Decision:
        if blocked:
            return Decision(REFUSE, blocked_why or "حاجة خطر، مش هتتعمل",
                            score=score, calibrated=self.calibrated)
        if self.group_gate is not None:
            # one witness is enough for a step that can be taken back; an irreversible
            # one needs corroboration, and the refusal names what is missing
            if grade:
                from .aci import corroborated
                ok, why = corroborated(grade, bool(reversible) if reversible is not None
                                       else (action_class or "").strip().lower()
                                       not in ("send", "delete", "pay", "call"))
                if not ok:
                    return Decision(ASK, why, score=score,
                                    calibrated=self.group_gate.global_.steps > 0)
            execute, threshold, why = self.group_gate.decide(app, action_class, score,
                                                             reversible)
            return Decision(EXECUTE if execute else ASK, why, score=score,
                            threshold=threshold,
                            calibrated=self.group_gate.global_.steps > 0)
        if not self.calibrated:
            return Decision(ASK, "مفيش ضمان معاير لسه: "
                                 + (self.calibration.note or "المعايرة ما اتعملتش"),
                            score=score, calibrated=False)
        threshold = self.calibration.threshold
        if score is not None and score >= threshold:
            return Decision(
                EXECUTE,
                f"الثقة {score:.2f} فوق العتبة {threshold:.2f}، والضمان إن أقل من "
                f"{self.calibration.target_level:.0%} من اللي بيتنفذ يطلع غلط، بثقة "
                f"{self.calibration.confidence_level:.0%}",
                score=score, threshold=threshold, calibrated=True)
        return Decision(ASK, f"الثقة {score if score is None else round(score, 2)} تحت العتبة "
                             f"{threshold:.2f}، فالأحسن تسأل",
                        score=score, threshold=threshold, calibrated=True)

    # ---------------------------------------------------------- persistence
    def save(self, path: str | None = None) -> str:
        path = path or self.path
        if not path:
            return ""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.status(), fh, ensure_ascii=False, indent=2)
        return path

    @classmethod
    def load(cls, path: str, controller_factory=_build_mapie) -> "RiskGate":
        gate = cls(controller_factory=controller_factory, path=path)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
                gate.calibration = Calibration(
                    target_level=data.get("target_level", DEFAULT_TARGET),
                    confidence_level=data.get("confidence_level", DEFAULT_CONFIDENCE),
                    threshold=data.get("threshold"),
                    valid_thresholds=data.get("valid_thresholds", 0),
                    samples=data.get("samples", 0), at=data.get("at", 0.0),
                    method=data.get("method", ""), note=data.get("note", ""))
            except (OSError, ValueError):
                pass
        return gate
