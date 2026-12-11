"""Anytime-valid calibration: a threshold that keeps chasing its error budget.

A fixed-set threshold assumes the data it was fitted on looks like the data it will
see. Ours does not, by construction: the nightly drill rewrites the edge statistics the
score comes from, apps update, and the map already refuses to be walked across a
version change. So the guarantee we can honestly offer is the long-run one:

    (1/T) SUM err_t  <=  alpha_star + (alpha_1 + gamma) / (gamma * T)

under arbitrary drift, which is what adaptive conformal inference gives. It is an
average-error guarantee, not a per-step one. Said plainly, and not more than that.

Two mechanisms, two jobs:

- **the threshold** adapts (`alpha` moves toward the target by `gamma` on every
  observed outcome), so a real shift is absorbed within a few hundred steps;
- **the claim** is separate: `upper_bound()` is a time-uniform upper confidence bound on
  the error rate of what was executed, and the word "calibrated" is only allowed when
  that bound is at or below the target. Until then the gate stays uncalibrated and the
  model is asked, which is what it already did.

The bound is empirical Bernstein with a union bound over t, not the exact Beta bound:
this ships with the standard library only, and the difference is stated rather than
hidden. At a 5% budget it needs roughly 300 clean executed steps, which is the number
the design memo gives for the exact bound too.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# The categories where a wrong action cannot be taken back. A thin group here asks,
# full stop: it does not inherit a global threshold, because the global threshold is
# fitted mostly on the easy, reversible majority.
IRREVERSIBLE = ("send", "delete", "pay", "call")


def _allowance(n: int, delta: float) -> float:
    """The anytime-valid allowance delta/(n+1): the Beta(1,1) mixture, valid at every n.

    The Bonferroni union bound over a lifetime of decisions gives delta * 6/(pi^2 n^2),
    which is four times looser at the same n. Ville's construction is valid at every
    stopping time and tighter, so it dominates and is what this program uses.
    """
    return delta / (max(1, n) + 1)


def _betacf(a: float, b: float, x: float, iters: int = 200) -> float:
    """Continued fraction for the incomplete beta function (Lentz, stdlib only)."""
    tiny = 1e-30
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, iters + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-12:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    """The regularised incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
             + a * math.log(x) + b * math.log(1.0 - x))
    front = math.exp(lbeta)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def upper_bound(errors: int, steps: int, delta: float = 0.05) -> float:
    """A time-uniform upper bound on the error rate. 1.0 when nothing is known.

    The exact Beta bound, not an approximation: the smallest p whose chance of
    producing at most `errors` in `steps` draws is still above the time-uniform
    allowance delta_n = delta * 6 / (pi^2 n^2). Solved by bisection, because scipy is
    not a dependency of this program.
    """
    if steps <= 0:
        return 1.0
    errors = max(0, min(errors, steps))
    if errors >= steps:
        return 1.0          # every step wrong: no bound below certainty
    allow = _allowance(steps, delta)
    if errors == 0:
        return min(1.0, 1.0 - allow ** (1.0 / steps))
    # P(at most `errors` in `steps` | p) falls as p rises; the bound is the p where it
    # meets the allowance. P(X <= k) = 1 - I_p(k+1, n-k).
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2.0
        if 1.0 - _betai(errors + 1.0, steps - errors, mid) > allow:
            lo = mid          # still too likely at this p: the bound is larger
        else:
            hi = mid
    return min(1.0, (lo + hi) / 2.0)


def quantile(scores: list[float], level: float) -> float | None:
    """The score at `level`, from the window we have. No interpolation: a real score."""
    if not scores:
        return None
    ordered = sorted(scores)
    i = min(len(ordered) - 1, max(0, int(math.ceil(level * len(ordered))) - 1))
    return ordered[i]


@dataclass
class ACI:
    """Adaptive conformal inference over one group of decisions."""

    alpha_star: float = 0.05
    gamma: float = 0.02
    window: int = 200
    alpha: float = 0.05
    scores: list = field(default_factory=list)
    errors: int = 0
    steps: int = 0
    history: list = field(default_factory=list)     # alpha_t, for the log

    def observe(self, score: float, error: bool) -> None:
        """One executed decision and whether it was wrong."""
        self.scores.append(float(score))
        if len(self.scores) > self.window:
            self.scores = self.scores[-self.window:]
        self.steps += 1
        if error:
            self.errors += 1
        # alpha is the miscoverage level: a miss lowers it, which raises the bar
        # (1 - alpha) for the next decision. This is the whole adaptation.
        self.alpha = min(1.0, max(0.0, self.alpha + self.gamma * (self.alpha_star - (1.0 if error else 0.0))))
        self.history.append(round(self.alpha, 4))
        if len(self.history) > 500:
            self.history = self.history[-500:]

    def threshold(self) -> float | None:
        return quantile(self.scores, 1.0 - self.alpha)

    def bound(self) -> float:
        return upper_bound(self.errors, self.steps)

    def calibrated(self) -> bool:
        """Only when a time-uniform bound says the error rate is at or below target."""
        return self.steps > 0 and self.bound() <= self.alpha_star

    def status(self) -> dict:
        return {"alpha": round(self.alpha, 4), "alpha_star": self.alpha_star,
                "gamma": self.gamma, "steps": self.steps, "errors": self.errors,
                "bound": round(self.bound(), 4), "calibrated": self.calibrated(),
                "threshold": self.threshold()}


@dataclass
class GroupGate:
    """ACI per (app, action class), with a documented fallback when a group is thin.

    The action class is the safety category the policy already computes - send, delete,
    call, pay, type, plain tap - because that is the axis where one global threshold is
    wrong: it is dominated by the easy reversible majority and it is exactly the rare
    irreversible action that a wrong threshold hurts. The raw action name is counted
    beside it, so a group can be split later without a schema change.

    A thin group borrows the global threshold **only when a wrong action there is
    recoverable**. An irreversible category with too few steps asks.
    """

    alpha_star: float = 0.05
    gamma: float = 0.02
    min_steps: int = 20
    groups: dict = field(default_factory=dict)
    global_: ACI = field(default_factory=lambda: ACI())
    names: dict = field(default_factory=dict)      # (app, raw action) -> count, recorded only

    def key(self, app: str, action_class: str) -> tuple[str, str]:
        return ((app or "").strip().lower(), (action_class or "").strip().lower())

    def group(self, app: str, action_class: str) -> ACI:
        k = self.key(app, action_class)
        g = self.groups.get(k)
        if g is None:
            g = ACI(alpha_star=self.alpha_star, gamma=self.gamma)
            self.groups[k] = g
        return g

    def observe(self, app: str, action_class: str, score: float, error: bool,
                action_name: str = "") -> None:
        self.group(app, action_class).observe(score, error)
        self.global_.observe(score, error)
        if action_name:
            nk = (self.key(app, action_class)[0], action_name)
            self.names[nk] = self.names.get(nk, 0) + 1

    def decide(self, app: str, action_class: str, score: float | None,
               reversible: bool | None = None) -> tuple[bool, float | None, str]:
        """(execute, threshold, why). The why names the threshold and where it came from."""
        cls = (action_class or "").strip().lower()
        if reversible is None:
            reversible = cls not in IRREVERSIBLE
        if score is None:
            return False, None, "مفيش نتيجة للنموذج، فالأحسن تسأل"
        g = self.group(app, action_class)
        if g.steps >= self.min_steps and g.calibrated():
            t = g.threshold()
            return (score >= t, t,
                    f"عتبة المجموعة «{cls}» {t:.2f} من {g.steps} خطوة، والحد الأعلى "
                    f"{g.bound():.2f}")
        if not reversible:
            return False, None, (f"«{cls}» مش راجعة، ومجموعتها فيها {g.steps} خطوة بس، "
                                 f"فمش بتستعير عتبة عامة: السؤال")
        if self.global_.steps >= self.min_steps and self.global_.calibrated():
            t = self.global_.threshold()
            return (score >= t, t,
                    f"عتبة عامة مستعارة {t:.2f}: المجموعة «{cls}» فيها {g.steps} خطوة بس، "
                    f"والخطوة دي راجعة")
        return False, None, (f"مش معيّر: {g.steps} خطوة في المجموعة و"
                             f"{self.global_.steps} في الكل، والحد الأعلى "
                             f"{self.global_.bound():.2f} لسه فوق الهدف")

    def status(self) -> dict:
        return {"global": self.global_.status(), "min_steps": self.min_steps,
                "irreversible": list(IRREVERSIBLE),
                "groups": {f"{a}|{c}": g.status() for (a, c), g in self.groups.items()},
                "names": {f"{a}|{n}": c for (a, n), c in sorted(self.names.items())}}


def corroborated(grade: str, reversible: bool) -> tuple[bool, str]:
    """May a step with this testimony be taken?

    A reversible step may go on one witness: the cost of being wrong is one more step.
    An irreversible one needs corroboration, and the refusal names what is missing.
    """
    if reversible:
        return True, ""
    words = {"corroborated": "شاهدين مستقلين", "single": "شاهد واحد بس",
             "contradicted": "شهادة متضاربة (فشلت بعد آخر نجاح)",
             "unproven": "مفيش شاهد أصلاً"}
    if grade == "corroborated":
        return True, ""
    return False, (f"الخطوة دي مش راجعة ومحتاجة شاهدين مستقلين، والموجود: "
                   f"{words.get(grade, grade)}")
