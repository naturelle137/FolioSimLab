"""Conformalised quantile regression (CQR) for forecast intervals.

Method: Romano, Patterson & Candès (2019), *Conformalized Quantile Regression*, NeurIPS.
For a calibration set of labels ``y`` with predicted lower/upper quantiles ``lo``/``hi`` the
conformity score is ``E = max(lo - y, y - hi)``. With ``n`` scores and miscoverage
``alpha`` the correction ``q`` is the ``ceil((n + 1) * (1 - alpha))``-th smallest score and
the calibrated interval is ``[lo - q, hi + q]``, which covers with probability at least
``1 - alpha`` for exchangeable data. If ``n`` is too small for that rank the correction is
undefined and a ``ValueError`` is raised (visible status, never an approximation).

Calibration data are taken from the *end of a walk-forward training segment* and separated
from the data the quantile model was fitted on and from every test fold by the label
horizon (purge); :func:`assert_disjoint` enforces that no calibration label overlaps a test
fold. The rolling variant recomputes the correction from the most recent realised scores
only (label ``t - lag`` is known at ``t`` for a horizon of ``lag`` samples), which tracks
drift. Floats are fine here: these are return quantiles, not money. Not investment advice.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass


def scores(y: Sequence[float], lo: Sequence[float], hi: Sequence[float]) -> list[float]:
    if not len(y) == len(lo) == len(hi):
        raise ValueError("y, lo and hi must have equal length")
    if not all(math.isfinite(v) for v in (*y, *lo, *hi)):
        raise ValueError("non-finite values")
    return [max(a - v, v - b) for v, a, b in zip(y, lo, hi, strict=True)]


def correction(conformity: Sequence[float], alpha: float) -> float:
    """Finite-sample CQR correction for miscoverage ``alpha``."""
    if not 0 < alpha < 1:
        raise ValueError("alpha must be in (0, 1)")
    s = sorted(conformity)
    rank = math.ceil((len(s) + 1) * (1 - alpha))
    if rank > len(s):
        raise ValueError(f"{len(s)} calibration samples too few for alpha={alpha}")
    return s[rank - 1]


def calibrate(
    y_cal: Sequence[float],
    lo_cal: Sequence[float],
    hi_cal: Sequence[float],
    lo: Sequence[float],
    hi: Sequence[float],
    alpha: float,
) -> tuple[list[float], list[float]]:
    """Widen (or tighten) ``[lo, hi]`` by the CQR correction fitted on the calibration set."""
    q = correction(scores(y_cal, lo_cal, hi_cal), alpha)
    return [v - q for v in lo], [v + q for v in hi]


def rolling_calibrate(
    y: Sequence[float],
    lo: Sequence[float],
    hi: Sequence[float],
    alpha: float,
    *,
    window: int,
    lag: int,
    seed: tuple[Sequence[float], Sequence[float], Sequence[float]] | None = None,
) -> tuple[list[float], list[float]]:
    """Adaptive CQR over a time-ordered test sequence.

    The interval at ``t`` uses only scores of samples ``<= t - lag`` (their labels are
    realised by ``t``), the latest ``window`` of them, optionally preceded by calibration
    ``seed`` scores. Raises when fewer scores than :func:`correction` needs are available.
    """
    if window < 1 or lag < 0:
        raise ValueError("window must be >= 1 and lag >= 0")
    own = scores(y, lo, hi)
    pool = scores(*seed) if seed is not None else []
    out_lo, out_hi = [], []
    for t in range(len(own)):
        known = pool + own[: max(0, t - lag + 1)]
        q = correction(known[-window:], alpha)
        out_lo.append(lo[t] - q)
        out_hi.append(hi[t] + q)
    return out_lo, out_hi


@dataclass(frozen=True)
class Split:
    train: list[int]
    calibration: list[int]


def split_calibration(train_idx: Sequence[int], fraction: float, horizon: int) -> Split:
    """Carve the last ``fraction`` of a training segment out as calibration window.

    The ``horizon`` samples before it are purged from the proper-training part so that no
    training label reaches into the calibration window.
    """
    idx = sorted(train_idx)
    if not 0 < fraction < 1 or horizon < 0:
        raise ValueError("fraction must be in (0, 1) and horizon >= 0")
    n_cal = int(len(idx) * fraction)
    if n_cal < 1:
        raise ValueError("calibration window is empty")
    cal = idx[len(idx) - n_cal :]
    train = [i for i in idx[: len(idx) - n_cal] if i + horizon < cal[0]]
    return Split(train, cal)


def assert_disjoint(calibration: Sequence[int], test: Sequence[int], horizon: int) -> None:
    """Calibration labels (spanning ``i .. i + horizon``) must not touch any test sample."""
    if not calibration or not test:
        raise ValueError("calibration and test indices must be non-empty")
    if max(calibration) + horizon >= min(test) and min(calibration) <= max(test) + horizon:
        raise ValueError("calibration window overlaps the test fold")
