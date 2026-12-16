"""Custom broker fee profiles are snapshotted into the portfolio config and used everywhere."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.sim.config import SimConfig
from foliosimlab.tax.fees import EXAMPLE_PROFILES, FeeProfile

NOW = datetime(2024, 1, 1, tzinfo=UTC)
# Invented values: flat 2.50 + 0.1 %, min 3.00, max 30.00; savings plans 0.5 % without flat part.
CUSTOM = {
    "name": "Mein Broker", "flat": "2.50", "percent": "0.001", "minimum": "3.00",
    "maximum": "30.00", "savings_plan_flat": "0", "savings_plan_percent": "0.005",
}  # fmt: skip
HOLD = {"kind": "target_weights", "weights": {"S": "1"}}


def make_client(tmp_path: Path, prices: dict[date, str]) -> TestClient:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    InstrumentMaster(engine).upsert(MasterInstrument("S", "Test S", "EUR", DataType.EQUITY))
    MarketStore(tmp_path).write_bars(
        [Bar("S", d, D(p), None, None, "t", f"t:{d}") for d, p in prices.items()], NOW
    )
    c = TestClient(create_app(tmp_path))
    assert c.put("/api/settings/fee-profiles/mein-broker", json=CUSTOM).status_code == 200
    return c


def backtest(c: TestClient, config: dict[str, Any], end: str = "2021-12-31") -> str:
    base = {"instruments": ["S"], "start_date": "2021-01-01", "strategy": HOLD}
    r = c.post("/api/backtests", json={"name": "t", "config": base | config, "end": end})
    assert r.status_code == 202, r.text
    return wait(c, r.json()["job_id"])


def wait(c: TestClient, job_id: str) -> str:
    for _ in range(300):
        j = c.get(f"/api/jobs/{job_id}").json()
        if j["state"] != "running":
            assert j["state"] == "done", j
            return str(j["portfolio_id"])
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def fees_of(c: TestClient, pid: str) -> list[tuple[str, D]]:
    """(order type, fee) per order from the journal; the fee follows its order."""
    out: list[tuple[str, D]] = []
    kind = ""
    for e in c.get(f"/api/portfolios/{pid}/journal").json():
        if e["type"] in ("Buy", "Sell"):
            kind = e["type"]
        elif e["type"] == "Fee":
            out.append((kind, D(e["payload"]["amount"]["amount"])))
    return out


def test_golden_buy_fee_custom_profile(tmp_path: Path) -> None:
    c = make_client(tmp_path, {date(2021, 1, 4): "10.00"})
    pid = backtest(c, {"start_capital": "1000", "broker_profile": "mein-broker"})
    # Hand-computed: 2.50 + 1000 * 0.001 = 3.50 (>= min 3.00, <= max 30.00); (1000 - 3.50) / 10.
    assert fees_of(c, pid) == [("Buy", D("3.50"))]
    assert c.get(f"/api/portfolios/{pid}").json()["positions"][0]["quantity"] == "99.650000"


def test_golden_maximum_and_minimum(tmp_path: Path) -> None:
    c = make_client(tmp_path, {date(2021, 1, 4): "10.00"})
    # 2.50 + 100000 * 0.001 = 102.50 -> capped at the maximum 30.00
    pid = backtest(c, {"start_capital": "100000", "broker_profile": "mein-broker"})
    assert fees_of(c, pid) == [("Buy", D("30.00"))]
    # 2.50 + 100 * 0.001 = 2.60 -> lifted to the minimum 3.00
    pid = backtest(c, {"start_capital": "100", "broker_profile": "mein-broker"})
    assert fees_of(c, pid) == [("Buy", D("3.00"))]


def test_golden_savings_plan_fee(tmp_path: Path) -> None:
    c = make_client(tmp_path, {date(2021, 1, 4): "10.00"})
    pid = backtest(
        c, {"start_capital": "0", "savings_amount": "100", "broker_profile": "mein-broker"}
    )
    assert fees_of(c, pid) == [("Buy", D("0.50"))]  # 100 * 0.5 %
    assert c.get(f"/api/portfolios/{pid}").json()["positions"][0]["quantity"] == "9.950000"


def test_golden_liquidation_costs(tmp_path: Path) -> None:
    c = make_client(tmp_path, {date(2021, 1, 4): "10.00", date(2021, 3, 1): "20.00"})
    pid = backtest(c, {"start_capital": "1000", "broker_profile": "mein-broker"}, "2021-03-01")
    last = c.get(f"/api/portfolios/{pid}/performance").json()["valuations"][-1]
    # 99.65 sh * 20.00 = 1993.00. Sell fee 2.50 + 1.993 = 4.493 -> 4.49 (neobroker would be 1.00).
    # The liquidation tax is computed on the sale itself (the sell fee is a separate cost):
    # gain 1993.00 - cost 1000.00 (incl. buy fee 3.50) = 993.00; allowance 2021: 801.00;
    # base 192.00: KapESt 25 % = 48.00, Soli 5.5 % = 2.64. Costs 4.49 + 48.00 + 2.64 = 55.13;
    # net 1993.00 - 55.13 = 1937.87.
    assert (last["value"], last["net_liquidation_value"]) == ("1993.00", "1937.87")


def test_golden_withdrawal_sale_fee(tmp_path: Path) -> None:
    prices = {date(2021, 1, 4): "10.00", date(2021, 2, 1): "10.00", date(2021, 3, 1): "20.00"}
    c = make_client(tmp_path, prices)
    pid = backtest(
        c,
        {"start_capital": "1000", "broker_profile": "mein-broker",
         "withdrawal": {"mode": "fixed", "amount": "100", "start": "2021-02", "end": "2021-02"}},
        end="2021-03-01",
    )  # fmt: skip
    fees = fees_of(c, pid)
    assert fees[0] == ("Buy", D("3.50"))
    sells = [e for e in c.get(f"/api/portfolios/{pid}/journal").json() if e["type"] == "Sell"]
    assert len(sells) == 1 and len(fees) == 2 and fees[1][0] == "Sell"
    proceeds = D(sells[0]["payload"]["quantity"]) * D(
        sells[0]["payload"]["price"]
    )  # gross sale value
    expected = max(D("2.50") + proceeds * D("0.001"), D("3.00"))
    assert fees[1][1] == expected.quantize(D("0.01"))


def test_editing_profile_after_creation_does_not_change_the_portfolio(tmp_path: Path) -> None:
    prices = {date(2021, 1, 4): "10.00", date(2021, 2, 1): "10.00", date(2021, 3, 1): "10.00"}
    c = make_client(tmp_path, prices)
    pid = backtest(c, {"start_capital": "1000", "savings_amount": "100",
                       "broker_profile": "mein-broker"}, end="2021-02-01")  # fmt: skip
    before = c.get(f"/api/portfolios/{pid}/journal").json()
    perf_before = c.get(f"/api/portfolios/{pid}/performance").json()
    stored = c.get(f"/api/portfolios/{pid}").json()["config"]["fee_profile"]
    assert stored["flat"] == "2.50" and stored["maximum"] == "30.00"
    # Edit the profile (and an example) in Settings; continue the portfolio.
    edited = CUSTOM | {"flat": "9.99", "percent": "0.01"}
    assert c.put("/api/settings/fee-profiles/mein-broker", json=edited).status_code == 200
    job = c.post(f"/api/portfolios/{pid}/advance", json={"to": "2021-03-01"}).json()
    wait(c, job["job_id"])
    after = c.get(f"/api/portfolios/{pid}/journal").json()
    assert after[: len(before)] == before  # history untouched
    new_fees = [f for f in fees_of(c, pid)[len(fees_of(c, pid)) - 1 :]]
    assert new_fees == [("Buy", D("0.50"))]  # still the snapshotted 0.5 % savings-plan rule
    assert (
        c.get(f"/api/portfolios/{pid}/performance").json()["valuations"][:2]
        == (perf_before["valuations"][:2])
    )
    # A new portfolio picks the edited values up.
    pid2 = backtest(c, {"start_capital": "1000", "broker_profile": "mein-broker"})
    assert fees_of(c, pid2) == [("Buy", D("19.99"))]  # 9.99 + 1000 * 1 %


def test_unknown_profile_is_422_with_message_key(tmp_path: Path) -> None:
    c = make_client(tmp_path, {date(2021, 1, 4): "10.00"})
    body = {"name": "t", "config": {"instruments": ["S"], "start_date": "2021-01-01",
                                    "start_capital": "1000", "broker_profile": "nope"}}  # fmt: skip
    r = c.post("/api/portfolios", json=body)
    assert r.status_code == 422 and r.json()["detail"] == "sim.fee_profile_unknown:nope"


def test_example_profile_snapshot_matches_legacy_config_results(tmp_path: Path) -> None:
    prices = {date(2021, 1, 4): "10.00", date(2021, 2, 1): "12.00"}
    c = make_client(tmp_path, prices)
    cfg = {"start_capital": "1000", "savings_amount": "100", "broker_profile": "direktbank"}
    new = backtest(c, cfg)
    # Legacy portfolio: stored config without the ``fee_profile`` key.
    legacy = backtest(c, cfg)
    engine = make_engine(tmp_path)
    with engine.begin() as conn:
        raw = conn.execute(text("SELECT config FROM sim_portfolio WHERE portfolio_id=:p"),
                           {"p": legacy}).scalar_one()  # fmt: skip
        import json

        d = json.loads(raw)
        assert d.pop("fee_profile")["name"] == "Direktbank (example)"
        conn.execute(text("UPDATE sim_portfolio SET config=:c WHERE portfolio_id=:p"),
                     {"c": json.dumps(d), "p": legacy})  # fmt: skip
    assert SimConfig.from_dict(d).fee_profile is None
    assert SimConfig.from_dict(d).fees() == EXAMPLE_PROFILES["direktbank"]
    j = c.post(f"/api/portfolios/{legacy}/advance", json={}).json()
    wait(c, j["job_id"])
    j = c.post(f"/api/portfolios/{new}/advance", json={}).json()
    wait(c, j["job_id"])
    assert fees_of(c, legacy) == fees_of(c, new)
    assert (
        c.get(f"/api/portfolios/{legacy}/performance").json()["valuations"]
        == (c.get(f"/api/portfolios/{new}/performance").json()["valuations"])
    )


def test_config_roundtrip_and_validation() -> None:
    fp = FeeProfile("X", flat=D("2.50"), maximum=D("30.00"), is_example=False)
    cfg = SimConfig(("S",), date(2021, 1, 1), D("1"), broker_profile="custom", fee_profile=fp)
    assert SimConfig.from_dict(cfg.to_dict()) == cfg and cfg.fees() == fp
    with pytest.raises(ValueError):
        SimConfig(("S",), date(2021, 1, 1), D("1"), broker_profile="custom")
    legacy = SimConfig(("S",), date(2021, 1, 1), D("1"))
    assert "fee_profile" not in legacy.to_dict()
