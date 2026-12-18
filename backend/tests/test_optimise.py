"""Optimiser tests on synthetic fixtures: analytic solutions, caps, infeasibility, look-ahead."""

import random
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.cli import main
from foliosimlab.app.server import create_app
from foliosimlab.data.ports import CorporateAction, CorporateActionKind
from foliosimlab.perf.optimise import (
    Constraints,
    OptimiseError,
    ledoit_wolf,
    optimise,
    solve,
)
from foliosimlab.sim.config import SimConfig
from test_sim import NOW, bars, world


def test_two_asset_min_variance_matches_analytic() -> None:
    # sigma1 = 0.2, sigma2 = 0.3, rho = 0.25 -> cov12 = 0.015
    cov = np.array([[0.04, 0.015], [0.015, 0.09]])
    # w1 = (s2^2 - c12) / (s1^2 + s2^2 - 2 c12) = (0.09 - 0.015) / (0.13 - 0.03) = 0.75
    w = solve(cov, np.zeros(2), ["equity"] * 2, objective="min_variance")
    assert w == pytest.approx([0.75, 0.25], abs=1e-5)


def test_mean_variance_matches_analytic_and_aversion_shifts_to_low_risk() -> None:
    cov = np.diag([0.04, 0.09])
    mean = np.array([0.05, 0.12])
    # Unconstrained interior optimum on sum(w)=1: w_i = (m_i - nu) / (lam * var_i);
    # lam = 4 -> nu from w1 + w2 = 1: (0.05 - nu)/0.16 + (0.12 - nu)/0.36 = 1 -> nu = 0.02486...
    nu = (0.05 / 0.16 + 0.12 / 0.36 - 1) / (1 / 0.16 + 1 / 0.36)
    expect = [(0.05 - nu) / 0.16, (0.12 - nu) / 0.36]
    w = solve(cov, mean, ["a", "b"], objective="mean_variance", risk_aversion=D(4))
    assert w == pytest.approx(expect, abs=1e-5)
    risky = solve(cov, mean, ["a", "b"], objective="mean_variance", risk_aversion=D("0.5"))
    safe = solve(cov, mean, ["a", "b"], objective="mean_variance", risk_aversion=D(50))
    assert risky[1] > w[1] > safe[1]


def test_caps_and_type_bounds_are_respected() -> None:
    cov = np.diag([0.01, 0.04, 0.09])
    types = ["equity", "equity", "fund"]
    w = solve(cov, np.zeros(3), types, objective="min_variance",
              constraints=Constraints(D("0.5")))  # fmt: skip
    assert w.max() <= 0.5 + 1e-6 and w.sum() == pytest.approx(1)
    bounded = Constraints(D(1), {"fund": (D("0.4"), D("0.6"))})
    w = solve(cov, np.zeros(3), types, objective="min_variance", constraints=bounded)
    assert 0.4 - 1e-6 <= w[2] <= 0.6 + 1e-6


def test_infeasible_constraints_give_clear_error() -> None:
    cov = np.eye(3) * 0.04
    with pytest.raises(OptimiseError, match=r"optimise\.infeasible"):  # 3 * 0.3 < 1
        solve(cov, np.zeros(3), ["a"] * 3, objective="min_variance",
              constraints=Constraints(D("0.3")))  # fmt: skip
    with pytest.raises(OptimiseError, match=r"optimise\.infeasible"):  # fund >= 0.8 but cap 0.5
        solve(cov, np.zeros(3), ["a", "a", "f"], objective="min_variance",
              constraints=Constraints(D("0.5"), {"f": (D("0.8"), D(1))}))  # fmt: skip
    with pytest.raises(OptimiseError, match=r"optimise\.invalid_max_weight"):
        solve(cov, np.zeros(3), ["a"] * 3, objective="min_variance",
              constraints=Constraints(D(0)))  # fmt: skip
    with pytest.raises(OptimiseError, match=r"optimise\.unknown_objective"):
        solve(cov, np.zeros(3), ["a"] * 3, objective="max_sharpe")


def test_ledoit_wolf_matches_naive_loops() -> None:
    x = np.array([[0.01, -0.02], [0.03, 0.01], [-0.02, 0.02], [0.0, -0.01]])
    n, p = x.shape
    c = x - x.mean(axis=0)
    s = [[sum(c[k, i] * c[k, j] for k in range(n)) / n for j in range(p)] for i in range(p)]
    mu = (s[0][0] + s[1][1]) / p
    d2 = sum((s[i][j] - (mu if i == j else 0)) ** 2 for i in range(p) for j in range(p))
    b2 = (
        sum(
            sum((c[k, i] * c[k, j] - s[i][j]) ** 2 for i in range(p) for j in range(p))
            for k in range(n)
        )
        / n**2
    )
    delta = min(b2, d2) / d2
    cov, got = ledoit_wolf(x)
    assert got == pytest.approx(delta) and 0 <= got <= 1
    want = [
        [(1 - delta) * s[i][j] + (delta * mu if i == j else 0) for j in range(p)] for i in range(p)
    ]
    assert cov == pytest.approx(np.array(want))


def test_ledoit_wolf_shrinks_less_with_more_data() -> None:
    rng = np.random.default_rng(0)
    scale = np.array([1.0, 2.0, 3.0, 4.0, 5.0])  # non-spherical truth
    few = ledoit_wolf(rng.normal(size=(20, 5)) * scale)[1]
    many = ledoit_wolf(rng.normal(size=(2000, 5)) * scale)[1]
    assert 0 < many < few <= 1


def _series(seed: int, n: int, scale: int) -> list[D]:
    rng = random.Random(seed)
    return [D(rng.randint(-scale, scale)) / 10000 for _ in range(n)]


def test_optimise_weights_sum_to_one_and_lower_risk_asset_dominates() -> None:
    rets = {"A": _series(1, 300, 50), "B": _series(2, 300, 200), "C": _series(3, 300, 120)}
    kinds = {"A": "equity", "B": "equity", "C": "fund"}
    out = optimise(rets, kinds, objective="min_variance", constraints=Constraints(D("0.6")))
    w = out["weights"]
    assert sum(w.values()) == 1 and max(w.values()) <= D("0.6") + D("0.000001")
    assert w["A"] > w["C"] > w["B"] and 0 < D(out["shrinkage"]) < 1
    assert out == optimise(rets, kinds, objective="min_variance", constraints=Constraints(D("0.6")))


def test_short_history_stops() -> None:
    out = optimise({"A": [D("0.01")] * 10}, {"A": "equity"}, objective="min_variance")
    assert out["status"] == "insufficient_history" and "weights" not in out


def _setup(tmp_path: Path) -> tuple[TestClient, date, Any]:
    w = world(tmp_path, ("A", "B"))
    d1 = date(2021, 1, 4)
    rng = random.Random(5)
    for iid, scale in (("A", 40), ("B", 150)):
        price, prices = D(100), {}
        for i in range(400):
            price *= 1 + D(rng.randint(-scale, scale)) / 10000
            prices[d1 + timedelta(i)] = str(price.quantize(D("0.0001")))
        bars(w, iid, prices)
    cfg = SimConfig(
        ("A", "B"), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"A": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p", d1 + timedelta(20))
    return TestClient(create_app(tmp_path)), d1, w


def test_optimise_endpoint_trades_and_no_lookahead(tmp_path: Path) -> None:
    client, d1, w = _setup(tmp_path)
    as_of = (d1 + timedelta(300)).isoformat()
    body: dict[str, Any] = {"objective": "min_variance", "as_of": as_of, "max_weight": "0.8"}
    r = client.post("/api/portfolios/p/optimise", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "ok" and out["observations"] == 300 and out["not_modelled"]
    assert sum(D(v) for v in out["weights"].values()) == 1
    assert D(out["weights"]["A"]) <= D("0.800001") and out["price_return_only"] is True
    trades = out["trades"]
    assert trades["status"] == "ok" and trades["items"][0]["side"] in ("buy", "sell")
    assert sum(D(i["delta_weight"]) for i in trades["items"]) == 0  # fully invested both sides
    # No look-ahead: a different as_of in the future of the data changes nothing about the past.
    later = client.post("/api/portfolios/p/optimise", json={**body, "as_of": "2030-01-01"}).json()
    assert later["status"] == "stale_data" and "weights" not in later
    assert later["instrument_ids"] == ["A", "B"]
    inside = client.post(
        "/api/portfolios/p/optimise", json={**body, "as_of": (d1 + timedelta(399)).isoformat()}
    ).json()
    assert inside["status"] == "ok" and inside["observations"] == 399
    assert client.post("/api/portfolios/p/optimise", json=body).json() == out
    # Infeasible caps -> 422 with the message key; unknown portfolio -> 404.
    bad = client.post("/api/portfolios/p/optimise", json={**body, "max_weight": "0.4"})
    assert bad.status_code == 422 and bad.json()["detail"] == "optimise.infeasible"
    assert client.post("/api/portfolios/zzz/optimise", json=body).status_code == 404
    assert (
        client.post("/api/portfolios/p/optimise", json={**body, "objective": "x"}).status_code
        == 422
    )


def test_data_gap_stops(tmp_path: Path) -> None:
    w = world(tmp_path, ("A", "B"))
    d1 = date(2021, 1, 4)
    for iid in ("A", "B"):
        days = [i for i in range(120) if not (iid == "B" and 50 <= i < 70)]  # 20-day hole in B
        bars(w, iid, {d1 + timedelta(i): str(100 + i % 7) for i in days})
    cfg = SimConfig(
        ("A", "B"), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"A": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    client = TestClient(create_app(tmp_path))
    body = {"objective": "min_variance", "as_of": (d1 + timedelta(119)).isoformat()}
    out = client.post("/api/portfolios/p/optimise", json=body).json()
    assert out["status"] == "data_gap" and "weights" not in out


def test_ignores_data_after_as_of(tmp_path: Path) -> None:
    client, d1, w = _setup(tmp_path)
    body = {"objective": "mean_variance", "as_of": (d1 + timedelta(200)).isoformat()}
    before = client.post("/api/portfolios/p/optimise", json=body).json()
    for iid in ("A", "B"):
        bars(w, iid, {d1 + timedelta(i): str(50 + 500 * (i % 2)) for i in range(250, 400)})
    after = client.post("/api/portfolios/p/optimise", json=body).json()
    assert before == after


def test_cli_optimise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    _setup(tmp_path)
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    code = main(["research", "optimise", "--portfolio", "p", "--objective", "min_variance",
                 "--as-of", "2021-12-01"])  # fmt: skip
    assert code == 0 and '"weights"' in capsys.readouterr().out
    assert main(["research", "optimise", "--portfolio", "zzz", "--objective", "min_variance"]) == 1


def test_split_without_factor_is_no_return(tmp_path: Path) -> None:
    client, d1, w = _setup(tmp_path)
    body = {"objective": "min_variance", "as_of": (d1 + timedelta(399)).isoformat()}
    before = client.post("/api/portfolios/p/optimise", json=body).json()
    # the same history, recorded as raw closes of a 2:1 split on day 200
    old = {b.day: b.close for b in w.store.bars("A")}
    bars(w, "A", {d: str(c * 2) for d, c in old.items() if d < d1 + timedelta(200)})
    split = CorporateAction("A", d1 + timedelta(200), CorporateActionKind.SPLIT, D(2), "test", "t")
    w.store.write_actions([split], NOW)
    after = client.post("/api/portfolios/p/optimise", json=body).json()
    assert after["weights"] == before["weights"] and after["price_return_only"] is True
