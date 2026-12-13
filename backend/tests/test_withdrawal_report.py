"""Annual withdrawal report: two-year fixture reconciled against the ledger events.

Setup as in ``test_withdrawal``: 500 sh of S bought 2024-01-02 for 5001.00 incl. the 1.00 fee
(cost basis 10.002 per share, § 20 Abs. 4 Satz 1 EStG); KapESt 25 % (§ 32d Abs. 1 EStG), Soli
5.5 % (SolZG § 4), allowance 1000 EUR per year (§ 20 Abs. 9 EStG).

2024-02-01, price 40.00: withdrawal 3471.82 -> sells q = 100.00x sh (hand computation in
``test_withdrawal``: value 4000.00, fee 1.00, cost 1000.20, gain 2998.80 - 1.00 = 2997.80...
the exact q comes from the bounded iteration, so the checks below are formulas in q).
2025-01-02, price 50.00: withdrawal 1000.00, a new tax year with a fresh allowance.
"""

import time
from datetime import date
from decimal import ROUND_HALF_EVEN
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.server import create_app
from foliosimlab.core.events import Fee, Sell, TaxPaid, TaxRefund, Withdrawal
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.perf.withdrawals import Snapshot, withdrawal_report
from foliosimlab.sim.config import SimConfig, WithdrawalPlan
from foliosimlab.strategy.base import Proposal, Side
from test_sim import NOW, bars, scripted, world

D1, D2, D3, D4 = date(2024, 1, 2), date(2024, 2, 1), date(2024, 12, 30), date(2025, 1, 2)


def cents(x: D) -> D:
    return x.quantize(D("0.01"), rounding=ROUND_HALF_EVEN)


def test_two_year_report_reconciles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world(tmp_path)
    bars(w, "S", {D1: "10.00", D2: "40.00", D3: "40.00", D4: "50.00", date(2025, 1, 3): "50.00"})
    scripted(w, monkeypatch, {D1: [Proposal("S", Side.BUY, amount=D("5001"))]})
    plan = WithdrawalPlan(D("3471.82"), 1, "2024-02", "2024-02")
    cfg = SimConfig(("S",), D1, D("5001"), withdrawal=plan)
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    ev = w.ledger.events("p")
    sells = [e for e in ev if isinstance(e, Sell)]
    assert len(sells) == 1 and sells[0].causation_id == "withdrawal:2024-02"
    q = sells[0].quantity
    snaps = [
        Snapshot("2024-01-02", D("5000.00")), Snapshot("2024-12-30", D("1600.00")),
        Snapshot("2025-01-03", D("1700.00")),
    ]  # fmt: skip
    rep = withdrawal_report("p", ev, snaps)
    y24 = rep["years"][0]
    value = cents(q * D("40"))
    cost = cents(D("5001") * q / D("500"))
    base = value - 1 - cost - D("1000")
    kapest = cents(base * D("0.25"))
    soli = cents(kapest * D("0.055"))
    assert y24["year"] == 2024
    assert y24["net"] == "3471.82" and y24["fees"] == "1.00"
    assert y24["proceeds"] == str(value)
    assert y24["realised_gain"] == str(value - 1 - cost)
    assert y24["taxes"] == {"kapest": str(kapest), "soli": str(soli), "kist": "0.00"}
    assert y24["gross"] == str(D("3471.82") + 1 + kapest + soli)
    assert y24["start_value"] == "5000.00" and y24["end_value"] == "1600.00"
    assert y24["rate"] == str((D("3471.82") / D("5000.00")).quantize(D("0.0001")))  # 0.6944
    # Reconciliation with the events (acceptance criteria).
    assert sum(D(y["net"]) for y in rep["years"]) == sum(
        e.amount.amount for e in ev if isinstance(e, Withdrawal)
    )
    paid = sum(e.amount.amount for e in ev if isinstance(e, TaxPaid))
    refunded = sum(e.amount.amount for e in ev if isinstance(e, TaxRefund))
    assert D(rep["total"]["tax_total"]) == paid - refunded == kapest + soli
    assert rep["total"]["end_value"] == "1700.00" and rep["flags"] == []


def test_second_year_and_unrelated_tax_not_attributed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = world(tmp_path)
    bars(w, "S", {D1: "10.00", D2: "40.00", D3: "40.00", D4: "50.00", date(2025, 1, 3): "50.00"})
    scripted(w, monkeypatch, {
        D1: [Proposal("S", Side.BUY, amount=D("5001"))],
        D3: [Proposal("S", Side.SELL, quantity=D("10"))],
    })  # fmt: skip
    cfg = SimConfig(("S",), D1, D("5001"), withdrawal=WithdrawalPlan(D("3471.82"), 1, "2024-02"))
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    ev = w.ledger.events("p")
    rep = withdrawal_report(
        "p", ev, [Snapshot("2024-12-30", D("100")), Snapshot("2025-01-03", None)]
    )
    assert [y["year"] for y in rep["years"]] == [2024, 2025]
    assert rep["years"][1]["end_value"] is None and rep["flags"] == ["withdrawal.value_missing"]
    # The strategy sale on 2024-12-30 and its tax are not part of the withdrawal report.
    plan_sells = [e for e in ev if isinstance(e, Sell) and e.causation_id]
    assert sum(D(y["proceeds"]) for y in rep["years"]) == sum(
        cents(e.quantity * e.price) for e in plan_sells
    )
    assert sum(D(y["fees"]) for y in rep["years"]) == sum(
        e.amount.amount for e in ev if isinstance(e, Fee) and e.causation_id
    )


def test_no_withdrawals_gives_empty_report() -> None:
    assert withdrawal_report("p", [], []) == {"years": [], "total": None, "flags": []}


def test_api_and_unknown_portfolio(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    InstrumentMaster(engine).upsert(MasterInstrument("S", "Test S", "EUR", DataType.EQUITY))
    MarketStore(tmp_path).write_bars(
        [Bar("S", d, D("10.00"), None, None, "t", "t") for d in (D1, D2)], NOW
    )
    client = TestClient(create_app(tmp_path))
    cfg: dict[str, Any] = {
        "instruments": ["S"],
        "start_date": "2024-01-01",
        "start_capital": "1000",
    }
    plain = client.post("/api/portfolios", json={"name": "P", "config": cfg}).json()["portfolio_id"]
    assert client.get(f"/api/portfolios/{plain}/withdrawals").json() == {
        "portfolio_id": plain, "has_plan": False, "years": [], "total": None, "flags": [],
    }  # fmt: skip
    planned = {**cfg, "withdrawal": {"amount": "100", "day": 1, "start": "2024-02"}}
    pid = client.post("/api/portfolios", json={"name": "W", "config": planned}).json()[
        "portfolio_id"
    ]
    job = client.post(f"/api/portfolios/{pid}/advance", json={"to": "2024-02-01"}).json()
    for _ in range(100):
        if client.get(f"/api/jobs/{job['job_id']}").json()["state"] != "running":
            break
        time.sleep(0.05)
    got = client.get(f"/api/portfolios/{pid}/withdrawals").json()
    assert got["has_plan"] and got["years"][0]["net"] == "100.00"
    assert client.get("/api/portfolios/nope/withdrawals").status_code == 404
