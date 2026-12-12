"""Golden tests for concentration/currency risk (hand-computed, synthetic portfolios)."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path

from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.perf.risk import Position, compute_risk
from foliosimlab.sim.config import SimConfig
from test_sim import NOW, bars, world


def test_golden_weights_hhi_and_splits() -> None:
    # Values 500 / 300 / 200 (total 1000): weights 0.5 / 0.3 / 0.2.
    # HHI = 0.25 + 0.09 + 0.04 = 0.38; top-1 0.5, top-3 = top-5 = 1.
    r = compute_risk(
        [
            Position("B", D("300"), "USD", "fund"),
            Position("A", D("500"), "EUR", "equity"),
            Position("C", D("200"), "EUR", "fund"),
        ]
    )
    assert r["status"] == "ok" and r["total"] == "1000"
    assert [p["instrument_id"] for p in r["positions"]] == ["A", "B", "C"]
    assert [p["weight"] for p in r["positions"]] == ["0.500000", "0.300000", "0.200000"]
    assert r["top_n"] == {"1": "0.500000", "3": "1.000000", "5": "1.000000"}
    assert r["herfindahl"] == "0.380000"
    assert r["currency"] == {"EUR": "0.700000", "USD": "0.300000"}
    assert r["asset_type"] == {"equity": "0.500000", "fund": "0.500000"}
    assert r["sector"] == {"unknown": "1.000000"}  # no sector data: never invented
    assert r["not_looked_through"] == ["B", "C"]


def test_sector_only_where_given_and_rounding_half_even() -> None:
    # 1/3 each -> 0.333333; HHI = 3 * (1/9) = 0.333333 (rounded half-even at 6 places).
    r = compute_risk(
        [
            Position("A", D("1"), "EUR", "equity", "tech"),
            Position("B", D("1"), "EUR", "equity"),
            Position("C", D("1"), "EUR", "equity", "tech"),
        ]
    )
    assert r["herfindahl"] == "0.333333"
    assert r["sector"] == {"tech": "0.666667", "unknown": "0.333333"}


def test_unpriced_position_stops_the_result_and_empty_portfolio() -> None:
    r = compute_risk([Position("A", D("10"), "EUR", "equity"), Position("B", None, "EUR", "fund")])
    assert (r["status"], r["unpriced"]) == ("incomplete", ["B"])
    assert "positions" not in r
    assert compute_risk([])["status"] == "empty"
    assert compute_risk([Position("A", D("0"), "EUR", "equity")])["status"] == "empty"


def test_risk_endpoint(tmp_path: Path) -> None:
    w = world(tmp_path)
    d1, d2 = date(2021, 1, 4), date(2021, 1, 5)
    bars(w, "S", {d1: "10", d2: "20"})
    cfg = SimConfig(
        ("S",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    r = client.get("/api/portfolios/p/risk").json()
    assert (r["status"], r["as_of"], r["herfindahl"]) == ("ok", "2021-01-05", "1.000000")
    assert r["positions"][0]["weight"] == "1.000000"
    assert r["positions"][0]["asset_type"] == "equity" and r["currency"] == {"EUR": "1.000000"}
    # Point in time: on the first day the position is valued at that day's price.
    first = client.get("/api/portfolios/p/risk?as_of=2021-01-04").json()
    assert first["total"] == "999.00" and first["as_of"] == "2021-01-04"
    assert client.get("/api/portfolios/unknown/risk").status_code == 404
