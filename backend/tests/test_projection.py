"""Golden tests for the Monte-Carlo goal projection (hand-computed, synthetic data)."""

import random
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.perf.projection import BLOCK_DAYS, project
from foliosimlab.sim.config import SimConfig
from test_sim import NOW, bars, world

KW: dict[str, Any] = {
    "start_value": D("1000"),
    "monthly_contribution": D("100"),
    "years": 1,
    "target": D("2000"),
}


def test_constant_return_matches_closed_form() -> None:
    r = D("0.001")
    g = (1 + r) ** BLOCK_DAYS
    expected = D("1000") * g**12 + D("100") * (g**12 - 1) / (g - 1)
    out = project([r] * 300, **KW, paths=100)
    final = {p: v[-1] for p, v in out["percentiles"].items()}
    assert set(final.values()) == {str(expected.quantize(D("0.01")))}
    assert out["percentiles"]["50"][0] == "1000.00"
    # Month 1 by hand: 1000 * g + 100 with g = 1.001**21.
    assert out["percentiles"]["50"][1] == str((1000 * g + 100).quantize(D("0.01")))
    assert out["probability"] == "0" if expected < 2000 else "1"


def test_zero_return_is_contributions_only() -> None:
    out = project([D(0)] * 300, **KW, paths=100)
    assert out["percentiles"]["95"][-1] == "2200.00" and out["probability"] == "1"
    assert project([D(0)] * 300, **{**KW, "target": D("2200.01")}, paths=100)["probability"] == "0"


def _noisy() -> list[D]:
    rng = random.Random(1)
    return [D(rng.randint(-150, 160)) / 10000 for _ in range(400)]


def test_deterministic_with_seed_and_ordered_percentiles() -> None:
    a = project(_noisy(), **KW, seed=7, paths=200)
    assert a == project(_noisy(), **KW, seed=7, paths=200)
    assert a != project(_noisy(), **KW, seed=8, paths=200)
    p = {k: [D(x) for x in v] for k, v in a["percentiles"].items()}
    for i in range(a["months"] + 1):
        col = [p[k][i] for k in ("5", "25", "50", "75", "95")]
        assert col == sorted(col)
    assert p["5"][-1] < p["95"][-1] and 0 < D(a["probability"]) < 1


def test_short_history_stops() -> None:
    out = project([D("0.01")] * 10, **KW)
    assert out["status"] == "insufficient_history" and "percentiles" not in out


def test_projection_endpoint(tmp_path: Path) -> None:
    w = world(tmp_path)
    d1 = date(2021, 1, 4)
    bars(w, "S", {d1: "10", d1 + timedelta(1): "10"})
    bars(w, "BM", {d1 + timedelta(i): str(100 + i) for i in range(300)})
    cfg = SimConfig(
        ("S",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    body = {"target": "5000", "years": 5, "monthly_contribution": "50", "paths": 200}
    short = client.post("/api/portfolios/p/projection", json=body).json()
    assert short["status"] == "insufficient_history"
    r = client.post("/api/portfolios/p/projection", json={**body, "benchmark": "BM"}).json()
    assert r["status"] == "ok" and r["return_source"] == "benchmark" and r["months"] == 60
    assert r["benchmark_price_return_only"] is True and r["not_modelled"]
    assert r == client.post("/api/portfolios/p/projection", json={**body, "benchmark": "BM"}).json()
    assert client.post("/api/portfolios/p/projection", json={**body, "years": 0}).status_code == 422
    assert client.post("/api/portfolios/zzz/projection", json=body).status_code == 404


def test_withdrawal_constant_return_matches_annuity() -> None:
    r = D("0.001")
    g = (1 + r) ** BLOCK_DAYS
    kw = {**KW, "years": 2, "monthly_withdrawal": D("50"), "withdrawal_start_month": 6}
    out = project([r] * 300, **kw, paths=50)
    v = D("1000")
    for m in range(1, 25):
        v = v * g + 100 if m <= 6 else v * g - 50
    assert {p[-1] for p in out["percentiles"].values()} == {str(v.quantize(D("0.01")))}
    assert out["success_probability"] == "1" and out["depletion_month"] == {
        "5": None,
        "25": None,
        "50": None,
    }


def test_zero_return_depletion_month_is_v0_over_w() -> None:
    kw = {**KW, "monthly_contribution": D(0), "years": 2, "monthly_withdrawal": D("100")}
    out = project([D(0)] * 300, **kw, paths=50)
    assert out["depletion_month"] == {"5": 10, "25": 10, "50": 10}
    assert out["success_probability"] == "0"
    assert out["percentiles"]["50"][10:] == ["0.00"] * 15  # stays 0


def test_indexation_and_no_withdrawal_unchanged() -> None:
    kw = {**KW, "monthly_contribution": D(0), "years": 3, "monthly_withdrawal": D("100")}
    # w = 100 in months 1..12, 110 in 13..24: 1000 lasts 10 months; with start 12: 12 free months.
    out = project(
        [D(0)] * 300, **{**kw, "indexation": D(10), "withdrawal_start_month": 12}, paths=20
    )
    assert out["depletion_month"]["50"] == 22
    base = project(_noisy(), **KW, seed=7, paths=200)
    same = project(_noisy(), **KW, seed=7, paths=200, monthly_withdrawal=D(0))
    assert base == same and base["success_probability"] == "1"


def test_withdrawal_endpoint_validates_start(tmp_path: Path) -> None:
    w = world(tmp_path)
    d1 = date(2021, 1, 4)
    bars(w, "S", {d1: "10"})
    cfg = SimConfig(
        ("S",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    body = {"target": "5000", "years": 1, "monthly_withdrawal": "10", "withdrawal_start_month": 13}
    assert client.post("/api/portfolios/p/projection", json=body).status_code == 422
