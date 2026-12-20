"""Long-only portfolio optimisation (research/suggestion tool; never places orders).

Objectives, on annualised quantities (``TRADING_DAYS`` = 252 daily returns per year; the caller
stops with ``prices_not_daily`` when the returns are not daily, ``perf.metrics.is_daily``):

* ``min_variance``:  minimise ``w' S w``
* ``mean_variance``: minimise ``(lambda / 2) * w' S w - m' w`` with risk aversion ``lambda > 0``
  (Markowitz 1952; the standard quadratic-utility form)

subject to ``w >= 0`` (long-only), ``sum(w) = 1`` (fully invested), ``w_i <= max_weight`` and
optional bounds ``lo <= sum(w_i of asset type) <= hi`` per asset type.

``S`` is the Ledoit-Wolf shrinkage covariance towards ``mu * I`` (``mu`` = average variance):
``S* = (1 - d) * S + d * mu * I`` with shrinkage intensity ``d = min(b2, d2) / d2``, where
``d2 = ||S - mu I||^2`` and ``b2 = (1 / n^2) * sum_k ||x_k x_k' - S||^2`` over the centred
observations ``x_k`` (Ledoit & Wolf 2004, "A well-conditioned estimator for large-dimensional
covariance matrices", J. Multivariate Analysis 88, eq. 2-3 and Lemma 3.1; ``||A||^2 = tr(AA')``
-- the factor ``1/p`` cancels in the ratio). ``m`` is the historical mean return: noisy by
nature and reported as such (``expected_returns: historical_mean``), never a forecast.

Money is ``Decimal`` everywhere; the solver works in ``float`` internally (convex optimisation
needs it) and only its rounded result leaves this module. Weights are quantised half-even to
``WEIGHT_PLACES`` and the rounding residual goes to the largest weight, so they sum to exactly
one. Unsolvable problems (caps below ``1/n``, contradictory bounds) are reported as
``OptimiseError("optimise.infeasible")``; nothing is relaxed silently.

Solver: Clarabel (Apache-2.0), shipped with CVXPY (optional extra ``optimise``).
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

import numpy as np

TRADING_DAYS = 252
WEIGHT_PLACES = Decimal("0.000001")
MIN_OBSERVATIONS = 60
OBJECTIVES = ("min_variance", "mean_variance")


class OptimiseError(ValueError):
    """Carries a message key (``optimise.*``) that the API/CLI surfaces as is."""


@dataclass(frozen=True)
class Constraints:
    max_weight: Decimal = Decimal(1)
    type_bounds: Mapping[str, tuple[Decimal, Decimal]] | None = None  # asset type -> (lo, hi)


def ledoit_wolf(returns: np.ndarray) -> tuple[np.ndarray, float]:
    """Shrinkage covariance (per observation period) and intensity; ``returns`` is n x p."""
    n, p = returns.shape
    if n < 2 or p < 1:
        raise OptimiseError("optimise.insufficient_history")
    x = returns - returns.mean(axis=0)
    s = x.T @ x / n
    mu = float(np.trace(s)) / p
    d2 = float(np.sum((s - mu * np.eye(p)) ** 2))
    b2 = float((np.sum(np.sum(x**2, axis=1) ** 2) - n * np.sum(s**2)) / n**2)
    if d2 <= 0:  # S is already mu * I
        return s, 0.0
    shrinkage = min(max(b2, 0.0), d2) / d2
    return (1 - shrinkage) * s + shrinkage * mu * np.eye(p), shrinkage


def _check(
    objective: str, risk_aversion: Decimal, constraints: Constraints, types: Sequence[str]
) -> None:
    if objective not in OBJECTIVES:
        raise OptimiseError("optimise.unknown_objective")
    if objective == "mean_variance" and risk_aversion <= 0:
        raise OptimiseError("optimise.invalid_risk_aversion")
    if not 0 < constraints.max_weight <= 1:
        raise OptimiseError("optimise.invalid_max_weight")
    for kind, (lo, hi) in (constraints.type_bounds or {}).items():
        if not 0 <= lo <= hi <= 1:
            raise OptimiseError("optimise.invalid_type_bounds")
        if kind not in types:
            raise OptimiseError("optimise.unknown_asset_type")


def solve(
    cov: np.ndarray,
    mean: np.ndarray,
    types: Sequence[str],
    *,
    objective: str,
    risk_aversion: Decimal = Decimal(1),
    constraints: Constraints = Constraints(),  # noqa: B008 (frozen)
) -> np.ndarray:
    """Optimal weights for an annualised covariance and mean; raises ``OptimiseError``."""
    _check(objective, risk_aversion, constraints, types)
    try:
        cp: Any = importlib.import_module("cvxpy")
    except ImportError as exc:  # optional extra `optimise`
        raise OptimiseError("optimise.solver_missing") from exc
    n = len(types)
    w = cp.Variable(n)
    variance = cp.quad_form(w, cp.psd_wrap(cov))
    if objective == "min_variance":
        goal = variance
    else:
        goal = float(risk_aversion) / 2 * variance - mean @ w
    rules = [w >= 0, cp.sum(w) == 1, w <= float(constraints.max_weight)]
    for kind, (lo, hi) in (constraints.type_bounds or {}).items():
        part = cp.sum(w[[i for i, t in enumerate(types) if t == kind]])
        rules += [part >= float(lo), part <= float(hi)]
    problem = cp.Problem(cp.Minimize(goal), rules)
    try:
        problem.solve(solver=cp.CLARABEL)
    except cp.SolverError as exc:
        raise OptimiseError("optimise.solver_failed") from exc
    if problem.status in ("infeasible", "infeasible_inaccurate"):
        raise OptimiseError("optimise.infeasible")
    if problem.status != "optimal" or w.value is None:
        raise OptimiseError("optimise.solver_failed")
    return np.clip(np.asarray(w.value, dtype=float), 0.0, None)


def _quantise(weights: np.ndarray) -> list[Decimal]:
    """Half-even to ``WEIGHT_PLACES``; the residual goes to the largest weight (sum = 1)."""
    q = [Decimal(repr(float(x))).quantize(WEIGHT_PLACES, rounding=ROUND_HALF_EVEN) for x in weights]
    top = max(range(len(q)), key=lambda i: q[i])
    q[top] += 1 - sum(q, Decimal(0))
    return q


def optimise(
    returns: Mapping[str, Sequence[Decimal]],
    asset_types: Mapping[str, str],
    *,
    objective: str,
    risk_aversion: Decimal = Decimal(1),
    constraints: Constraints = Constraints(),  # noqa: B008 (frozen)
) -> dict[str, Any]:
    """Target weights for aligned per-instrument return series (same dates, same length)."""
    ids = sorted(returns)
    lengths = {len(returns[i]) for i in ids}
    if not ids or len(lengths) != 1:
        raise OptimiseError("optimise.misaligned_returns")
    n_obs = lengths.pop()
    if n_obs < MIN_OBSERVATIONS:
        return {
            "status": "insufficient_history",
            "observations": n_obs,
            "minimum": MIN_OBSERVATIONS,
        }
    data = np.array([[float(r) for r in returns[i]] for i in ids]).T
    cov, shrinkage = ledoit_wolf(data)
    cov_a, mean_a = cov * TRADING_DAYS, data.mean(axis=0) * TRADING_DAYS
    types = [asset_types[i] for i in ids]
    w = solve(
        cov_a, mean_a, types, objective=objective, risk_aversion=risk_aversion,
        constraints=constraints,
    )  # fmt: skip
    vol = float(np.sqrt(w @ cov_a @ w))
    return {
        "status": "ok",
        "objective": objective,
        "weights": dict(zip(ids, _quantise(w), strict=True)),
        "expected_volatility": str(Decimal(repr(vol)).quantize(WEIGHT_PLACES, ROUND_HALF_EVEN)),
        "historical_mean_return": str(
            Decimal(repr(float(mean_a @ w))).quantize(WEIGHT_PLACES, ROUND_HALF_EVEN)
        ),
        "shrinkage": str(Decimal(repr(shrinkage)).quantize(WEIGHT_PLACES, ROUND_HALF_EVEN)),
        "observations": n_obs,
        "expected_returns": "historical_mean",
    }
