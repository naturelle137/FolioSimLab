"""CQR on synthetic data: an overconfident model is repaired; no network, no weights."""

import random
from statistics import NormalDist
from typing import Any

import pytest

from foliosimlab.research.calibration import binomial_band, coverage_report
from foliosimlab.research.conformal import (
    assert_disjoint,
    calibrate,
    correction,
    rolling_calibrate,
    scores,
    split_calibration,
)
from foliosimlab.research.gates import GateError, evaluate_coverage, load_gates

Z90 = NormalDist().inv_cdf(0.95)


def _data(
    n: int, seed: int, sigma: float = 1.0, claimed: float = 0.5
) -> tuple[list[float], list[float], list[float]]:
    """True noise sigma; the model claims sigma*claimed (overconfident)."""
    rng = random.Random(seed)
    y = [rng.gauss(0, sigma) for _ in range(n)]
    half = Z90 * sigma * claimed
    return y, [-half] * n, [half] * n


def test_correction_golden() -> None:
    # n=9, alpha=0.2 -> rank ceil(10*0.8)=8 -> 8th smallest of 1..9
    assert correction([float(i) for i in (9, 1, 5, 2, 3, 4, 6, 7, 8)], 0.2) == 8.0
    with pytest.raises(ValueError, match="too few"):
        correction([1.0] * 5, 0.1)
    assert scores([0.0, 3.0, -2.0], [-1, -1, -1], [1, 1, 1]) == [-1.0, 2.0, 1.0]


def test_overconfident_model_restored_within_tolerance() -> None:
    y_cal, lo_cal, hi_cal = _data(2000, 1)
    y, lo, hi = _data(5000, 2)
    clo, chi = calibrate(y_cal, lo_cal, hi_cal, lo, hi, 0.1)
    rows: list[dict[str, Any]] = [
        {"fold": i % 5, "horizon": 5, "level": 0.9, "y": a, "lo": b, "hi": c, "clo": d, "chi": e}
        for i, (a, b, c, d, e) in enumerate(zip(y, lo, hi, clo, chi, strict=True))
    ]
    rep = coverage_report(rows)
    pooled = next(r for r in rep["coverage"] if r["fold"] is None)
    assert pooled["raw_coverage"] < 0.6
    assert abs(pooled["conformal_coverage"] - 0.9) <= 0.02
    assert pooled["conformal_width"] > pooled["raw_width"] and pooled["in_band"]
    assert len([r for r in rep["coverage"] if r["fold"] is not None]) == 5
    gates = load_gates()
    assert evaluate_coverage(rep, gates)["coverage"]
    # the uncalibrated interval is refused
    raw = [{**r, "clo": r["lo"], "chi": r["hi"]} for r in rows]
    refused = evaluate_coverage(coverage_report(raw), gates)
    assert not refused["coverage"] and not refused["coverage_h5"]


def test_gate_fails_closed() -> None:
    gates = load_gates()
    with pytest.raises(GateError):
        evaluate_coverage({"coverage": []}, gates)
    with pytest.raises(GateError):
        evaluate_coverage({}, gates)
    small = [
        {"fold": 0, "horizon": 1, "level": 0.9, "y": 0.0, "lo": -1, "hi": 1, "clo": -1, "chi": 1}
    ] * 10
    assert not evaluate_coverage(coverage_report(small), gates)["coverage"]  # n < min_n


def test_rolling_tracks_drift() -> None:
    rng = random.Random(3)
    n = 3000
    # volatility triples halfway; the model keeps claiming sigma=1
    y = [rng.gauss(0, 1 if t < n // 2 else 3) for t in range(n)]
    lo, hi = [-Z90] * n, [Z90] * n
    seed = _data(500, 4, claimed=1.0)
    static_lo, static_hi = calibrate(seed[0], seed[1], seed[2], lo, hi, 0.1)
    roll_lo, roll_hi = rolling_calibrate(y, lo, hi, 0.1, window=300, lag=5, seed=seed)

    def cov(a: list[float], b: list[float]) -> float:
        s = slice(n // 2 + 600, n)
        return sum(x <= v <= z for v, x, z in zip(y[s], a[s], b[s], strict=True)) / len(y[s])

    assert cov(static_lo, static_hi) < 0.7
    assert abs(cov(roll_lo, roll_hi) - 0.9) <= 0.04


def test_rolling_uses_only_realised_labels() -> None:
    lo, hi = [-1.0] * 40, [1.0] * 40
    y = [0.0] * 40
    y[29] = y[30] = 100.0
    seed = ([0.0] * 30, [-1.0] * 30, [1.0] * 30)
    out_lo, _ = rolling_calibrate(y, lo, hi, 0.5, window=3, lag=5, seed=seed)
    # label 30 only becomes known at t=35; every score before is -1 (inside the interval)
    assert out_lo[34] == 0.0
    assert out_lo[35] == -100.0  # score 100 - 1 = 99


def test_calibration_never_overlaps_test_folds() -> None:
    horizon = 5
    train = list(range(0, 200))
    sp = split_calibration(train, 0.25, horizon)
    assert not set(sp.train) & set(sp.calibration)
    assert max(sp.train) + horizon < min(sp.calibration)
    test = list(range(200 + horizon, 260))
    assert_disjoint(sp.calibration, test, horizon)
    with pytest.raises(ValueError, match="overlaps"):
        assert_disjoint(sp.calibration, list(range(190, 260)), horizon)
    with pytest.raises(ValueError, match="overlaps"):
        assert_disjoint(sp.calibration, list(range(196, 260)), horizon)  # label reaches test


def test_binomial_band_golden() -> None:
    lo, hi = binomial_band(100, 0.9)
    assert (lo, hi) == (0.84, 0.95)
