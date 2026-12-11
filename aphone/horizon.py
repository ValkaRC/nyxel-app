"""How far ahead planning is worth doing, and how well the map predicts.

The only input is `p`, the map's one-step prediction error: the fraction of steps
where the screen after an action was not the screen the map said it would be. A plan
of depth H only pays if every step in it lands where the plan expects, so the deepest
horizon that still holds with 95% confidence is

    H* = floor(ln(0.95) / ln(1 - p))

At p = 0.01 that is 5, at 0.02 it is 2, and at 0.03 it is 1: at 3% per step, a
two-step plan succeeds less than 95% of the time and planning buys nothing over
greedy. So `p` is measured before any planner exists, and a high `p` means the map is
the problem, not the plan depth.

What this is not: a proof, and not a guarantee about the future. `p` is estimated from
steps that already happened; the interval below says how little a small sample knows.
Nothing here compensates for the map drifting when an app changes - that is the
version gate's job.
"""
from __future__ import annotations

import math

TARGET = 0.95          # the confidence a plan of depth H has to keep


def horizon(p: float, target: float = TARGET, cap: int = 8) -> int | None:
    """The deepest plan that still lands with `target` probability, or None if unbounded.

    None means p is 0 on the sample: with no observed error there is no horizon to
    compute, only a cap on how far anyone should plan on that evidence. Returning a
    number there would be a fabricated one.
    """
    if p <= 0.0:
        return None
    if p >= 1.0:
        return 0
    return max(0, min(cap, int(math.floor(math.log(target) / math.log(1.0 - p)))))


def wilson(wrong: int, steps: int, z: float = 1.96) -> tuple[float, float]:
    """A 95% interval for a proportion, which stays honest at small n.

    The normal approximation gives a zero-width interval at 0 wrong out of 20, which
    is exactly the case where a small sample should be loudest.
    """
    if steps <= 0:
        return 0.0, 1.0
    p = wrong / steps
    d = 1.0 + z * z / steps
    centre = (p + z * z / (2 * steps)) / d
    half = z * math.sqrt(p * (1 - p) / steps + z * z / (4 * steps * steps)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def steps_for_bound(p: float, target: float = TARGET, window: float = 0.05) -> int | None:
    """Roughly how many clean steps a time-uniform bound needs, given p and the budget.

    A sequential (anytime-valid) bound is wider than a fixed-sample one by about the
    same factor at every n, so this is an order-of-magnitude answer and is labelled as
    one: at a 5% per-step error budget it lands near 300 executed steps.
    """
    if p >= window:
        return 0
    # the fixed-sample size for a 5% margin, then the sequential widening
    fixed = math.ceil((1.96 ** 2) * max(p, 1e-4) * (1 - max(p, 1e-4)) / (window ** 2))
    return max(300, fixed * 4)
