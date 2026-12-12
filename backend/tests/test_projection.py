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
