"""Withdrawal plan (fixed amount, sell-to-fund): golden tests with hand-computed values.

Common setup: tax year 2024 (Sparer-Pauschbetrag 1000 EUR, § 20 Abs. 9 EStG; KapESt 25 %
§ 32d Abs. 1 EStG; Soli 5.5 % SolZG § 4), neobroker profile (flat fee 1.00 per order). A stock is
bought on 2024-01-02 with 5001 EUR: fee 1.00, 500 sh at 10.00, cost basis 5001.00 incl. the fee
(§ 20 Abs. 4 Satz 1 EStG), i.e. 10.002 per share. The withdrawal falls due on 2024-02-01.
"""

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
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import SimConfig, WithdrawalPlan
from foliosimlab.strategy.base import Proposal, Side
from test_sim import NOW, World, bars, scripted, world

D1, D2, D3 = date(2024, 1, 2), date(2024, 2, 1), date(2024, 3, 1)


def cents(x: D) -> D:
    return x.quantize(D("0.01"), rounding=ROUND_HALF_EVEN)


def net_taxes(ev: list[Any]) -> dict[str, D]:
    """Tax per kind net of refunds (the sell fee lowers the gain after the first settlement)."""
    out: dict[str, D] = {}
    for e in ev:
        if isinstance(e, TaxPaid | TaxRefund):
            sign = 1 if isinstance(e, TaxPaid) else -1
            out[e.kind] = out.get(e.kind, D(0)) + sign * e.amount.amount
    return out


def setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, price2: str, amount: str, **kw: Any
) -> World:
    w = world(tmp_path)
    bars(w, "S", {D1: "10.00", D2: price2, D3: price2})
    scripted(w, monkeypatch, {D1: [Proposal("S", Side.BUY, amount=D("5001"))]})
    cfg = SimConfig(
        ("S",),
        D1,
        D("5001"),
        withdrawal=WithdrawalPlan(D(amount), 1, "2024-02", kw.get("end", "2024-02")),
    )
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    return w


def test_withdrawal_from_cash_only(tmp_path: Path) -> None:
    w = world(tmp_path)
    bars(w, "S", {D1: "10.00", D2: "10.00"})
    cfg = SimConfig(("S",), D1, D("5001"), withdrawal=WithdrawalPlan(D("1000"), 1, "2024-02"))
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    ev = w.ledger.events("p")
    wd = [e for e in ev if isinstance(e, Withdrawal)]
    # 5001 - 1000 = 4001; no sale, no fee, no tax.
    assert [(e.amount.amount, e.causation_id) for e in wd] == [(D("1000"), "withdrawal:2024-02")]
    assert w.ledger.state("p").cash == {"EUR": D("4001.00")}
    assert not any(isinstance(e, Sell | Fee | TaxPaid) for e in ev)
    rec = [d for d in list_decisions(w.engine, "p") if d.kind == "withdrawal"]
    assert [(d.outcome, d.reason_key, d.payload["sales"]) for d in rec] == [
        ("executed", "withdrawal_from_cash", [])
    ]
    assert w.ledger.rebuild("p").to_dict() == w.ledger.state("p").to_dict()


def test_sale_with_gain_above_allowance_is_grossed_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Price 40.00 on 2024-02-01. Selling q shares: value 40q, fee 1.00, cost 10.002q,
    # gain 29.998q - 1, base = gain - 1000, KapESt 25 % of base, Soli 5.5 % of KapESt.
    # q = 100: value 4000.00, cost 1000.20, gain 2998.80, base 1998.80, KapESt 499.70,
    # Soli 27.4835 -> 27.48; cash 4000 - 1 - 499.70 - 27.48 = 3471.82 = the withdrawal.
    w = setup(tmp_path, monkeypatch, "40.00", "3471.82")
    ev = w.ledger.events("p")
    sells = [e for e in ev if isinstance(e, Sell)]
    assert len(sells) == 1
    q = sells[0].quantity
    assert D("100") <= q < D("100.01")  # the bounded iteration lands on the exact amount
    value = cents(q * D("40"))
    cost = cents(D("5001") * q / D("500"))
    base = value - 1 - cost - D("1000")
    kapest = cents(base * D("0.25"))
    soli = cents(kapest * D("0.055"))
    taxes = net_taxes(ev)
    assert taxes == {"kapest": kapest, "soli": soli}
    cash = w.ledger.state("p").cash["EUR"]
    assert cash == value - 1 - kapest - soli - D("3471.82")
    assert D("0") <= cash < D("0.05")  # withdrawal paid in full, cash never negative
    assert [e.amount.amount for e in ev if isinstance(e, Withdrawal)] == [D("3471.82")]
    rec = [d for d in list_decisions(w.engine, "p") if d.kind == "withdrawal"][0]
    assert rec.reason_key == "withdrawal_sold_to_fund"
    assert D(rec.payload["tax"]) == kapest + soli and rec.payload["fees"] == "1.00"
    assert [s["instrument_id"] for s in rec.payload["sales"]] == ["S"]
    assert w.ledger.rebuild("p").to_dict() == w.ledger.state("p").to_dict()


def test_sale_at_a_loss_pays_no_tax(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Price 5.00: selling q = 200.2 gives value 1001.00, fee 1.00 -> cash exactly 1000.00.
    # Cost 10.002 * 200.2 = 2002.40; proceeds 1000.00; loss 1002.40 enters the stock loss pot
    # (§ 20 Abs. 6 Satz 4 EStG): no KapESt, no Soli.
    w = setup(tmp_path, monkeypatch, "5.00", "1000")
    ev = w.ledger.events("p")
    assert [(e.quantity, e.price) for e in ev if isinstance(e, Sell)] == [(D("200.2"), D("5.00"))]
    assert not any(isinstance(e, TaxPaid) for e in ev)
    assert w.ledger.state("p").cash == {"EUR": D("0.00")}
    assert w.ledger.state("p").positions() == {"S": D("299.8")}
    assert w.ledger.state("p").realised[0].pnl == D("-1002.40")


def test_equity_fund_teilfreistellung(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world(tmp_path)
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    bars(w, "E", {D1: "10.00", D2: "40.00"})
    scripted(w, monkeypatch, {D1: [Proposal("E", Side.BUY, amount=D("5001"))]})
    # q = 100: value 4000.00, gain 2998.80, 30 % exempt (§ 20 Abs. 1 InvStG) -> 2099.16,
    # base 1099.16, KapESt 274.79, Soli 15.11345 -> 15.11; cash 4000 - 1 - 274.79 - 15.11
    # = 3709.10 = the withdrawal.
    cfg = SimConfig(("E",), D1, D("5001"), withdrawal=WithdrawalPlan(D("3709.10"), 1, "2024-02"))
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    ev = w.ledger.events("p")
    q = next(e.quantity for e in ev if isinstance(e, Sell))
    assert D("100") <= q < D("100.01")
    value = cents(q * D("40"))
    gain = value - 1 - cents(D("5001") * q / D("500"))
    base = cents(gain * D("0.7")) - D("1000")
    kapest = cents(base * D("0.25"))
    taxes = net_taxes(ev)
    assert taxes == {"kapest": kapest, "soli": cents(kapest * D("0.055"))}
    cash = w.ledger.state("p").cash["EUR"]
    assert D("0") <= cash < D("0.05")


def test_shortfall_sells_everything_and_skips_later_withdrawals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Price 10.00: everything sells for 5000.00, fee 1.00; loss 2.00 (5001 cost) -> no tax.
    # The remaining 4999.00 is withdrawn; the March withdrawal is skipped.
    w = setup(tmp_path, monkeypatch, "10.00", "20000")
    ev = w.ledger.events("p")
    assert [e.amount.amount for e in ev if isinstance(e, Withdrawal)] == [D("4999.00")]
    st = w.ledger.state("p")
    assert st.cash == {"EUR": D("0.00")} and st.positions() == {}
    rec = [d for d in list_decisions(w.engine, "p") if d.kind == "withdrawal"]
    assert [(d.outcome, d.reason_key) for d in rec] == [("shortfall", "withdrawal_shortfall")]
    # Continuing does not book further withdrawals (the status survives a restart).
    w.sim.advance("p")
    assert sum(isinstance(e, Withdrawal) for e in w.ledger.events("p")) == 1
    assert w.sim.withdrawal_shortfall("p")


def test_split_run_equals_single_run_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(path: Path, split: bool) -> list[Any]:
        w = world(path)
        bars(w, "S", {D1: "10.00", D2: "40.00", D3: "45.00", date(2024, 4, 1): "30.00"})
        scripted(w, monkeypatch, {D1: [Proposal("S", Side.BUY, amount=D("5001"))]})
        cfg = SimConfig(("S",), D1, D("5001"), withdrawal=WithdrawalPlan(D("800"), 1, "2024-02"))
        w.sim.create("p", "t", cfg, NOW)
        if split:
            w.sim.advance("p", D2)
        w.sim.advance("p")
        assert w.ledger.rebuild("p").to_dict() == w.ledger.state("p").to_dict()
        return [(type(e).__name__, e.event_time, str(e)) for e in w.ledger.events("p")]

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one, two = run(tmp_path / "a", False), run(tmp_path / "b", True)
    assert one == two
    assert sum(1 for n, *_ in one if n == "Withdrawal") == 3  # Feb, Mar, Apr


def test_missing_price_stops_the_withdrawal_visibly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = world(tmp_path, ("S", "T"))
    bars(w, "S", {D1: "10.00", D2: "10.00", date(2024, 3, 4): "10.00"})
    bars(w, "T", {D1: "10.00", date(2024, 1, 30): "10.00"})  # on 2024-02-01 T is stale
    scripted(w, monkeypatch, {D1: [Proposal("S", Side.BUY, amount=D("2501")),
                                   Proposal("T", Side.BUY, amount=D("2500"))]})  # fmt: skip
    cfg = SimConfig(("S", "T"), D1, D("5001"), withdrawal=WithdrawalPlan(D("1000"), 1, "2024-02"))
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p", D2)
    assert not any(isinstance(e, Withdrawal) for e in w.ledger.events("p"))
    rec = [d for d in list_decisions(w.engine, "p") if d.kind == "withdrawal"]
    assert [(d.outcome, d.reason_key) for d in rec] == [("rejected", "price_stale")]


def test_missed_months_catch_up(tmp_path: Path) -> None:
    w = world(tmp_path)
    bars(w, "S", {D1: "10.00", date(2024, 4, 2): "10.00"})
    cfg = SimConfig(
        ("S",), D1, D("5001"), withdrawal=WithdrawalPlan(D("100"), 31, "2024-02", "2024-03")
    )
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    keys = [e.causation_id for e in w.ledger.events("p") if isinstance(e, Withdrawal)]
    assert keys == ["withdrawal:2024-02", "withdrawal:2024-03"]  # end 2024-03: no April payment


def test_plan_validation_and_old_configs_load() -> None:
    good: dict[str, Any] = {"amount": D("1"), "day": 1, "start": "2024-02"}
    for bad in (
        {"amount": D("0")}, {"day": 0}, {"day": 32}, {"start": "2024-13"},
        {"start": "2024-2"}, {"end": "2024-01"},
    ):  # fmt: skip
        with pytest.raises(ValueError):
            WithdrawalPlan(**{**good, **bad})
    cfg = SimConfig(("S",), D1, D("1"), withdrawal=WithdrawalPlan(D("5"), 3, "2024-02"))
    assert SimConfig.from_dict(cfg.to_dict()) == cfg
    old = SimConfig(("S",), D1, D("1")).to_dict()
    del old["withdrawal"]  # a config stored before the plan existed
    assert SimConfig.from_dict(old).withdrawal is None


def test_api_accepts_and_returns_the_plan(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    InstrumentMaster(engine).upsert(MasterInstrument("S", "Test S", "EUR", DataType.EQUITY))
    MarketStore(tmp_path).write_bars(
        [Bar("S", d, D("10.00"), None, None, "t", "t") for d in (D1, D2, D3)], NOW
    )
    client = TestClient(create_app(tmp_path))
    cfg: dict[str, Any] = {
        "instruments": ["S"], "start_date": "2024-01-01", "start_capital": "1000",
        "withdrawal": {"amount": "100", "day": 1, "start": "2024-02"},
    }  # fmt: skip
    r = client.post("/api/portfolios", json={"name": "W", "config": cfg})
    assert r.status_code == 201, r.text
    pid = r.json()["portfolio_id"]
    got = client.get(f"/api/portfolios/{pid}").json()
    assert got["config"]["withdrawal"] == {
        "amount": "100",
        "day": 1,
        "start": "2024-02",
        "end": None,
    }
    assert got["withdrawal_status"] == "active"
    plain = client.post(
        "/api/portfolios", json={"name": "P", "config": {**cfg, "withdrawal": None}}
    )
    assert (
        client.get(f"/api/portfolios/{plain.json()['portfolio_id']}").json()["withdrawal_status"]
        is None
    )
    bad = {**cfg, "withdrawal": {"amount": "0", "start": "2024-02"}}
    assert client.post("/api/portfolios", json={"name": "B", "config": bad}).status_code == 422
