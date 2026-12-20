"""Simulation engine tests; expected values are hand-computed in the comments."""

import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.ledger_service import LedgerService, encode_event
from foliosimlab.app.server import create_app
from foliosimlab.core.events import (
    Buy,
    Deposit,
    DividendPaid,
    Fee,
    Sell,
    Split,
    TaxPaid,
    Withdrawal,
)
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import DividendMode, Execution, SimConfig, SimNotModelled
from foliosimlab.sim.counterfactual import Alternative, fork
from foliosimlab.sim.engine import Simulator, fund_prices
from foliosimlab.strategy.base import Proposal, Side, StepContext

NOW = datetime(2024, 1, 1, tzinfo=UTC)


@dataclass
class World:
    sim: Simulator
    ledger: LedgerService
    store: MarketStore
    engine: Engine


def world(tmp_path: Path, instruments: tuple[str, ...] = ("S",)) -> World:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    ledger = LedgerService(engine)
    for i in instruments:
        ledger.add_instrument(Instrument(i, InstrumentType.STOCK, "EUR"))
    store = MarketStore(tmp_path)
    return World(Simulator(ledger, store, engine), ledger, store, engine)


def bars(w: World, iid: str, prices: dict[date, str]) -> None:
    w.store.write_bars(
        [Bar(iid, d, D(p), None, None, "t", f"t:{d}") for d, p in prices.items()], NOW
    )


def action(w: World, iid: str, day: date, kind: CorporateActionKind, value: str) -> None:
    w.store.write_actions([CorporateAction(iid, day, kind, D(value), "t", f"t:{day}")], NOW)


def months() -> list[date]:
    return [date(y, m, 4) for y in (2021, 2022, 2023) for m in range(1, 13)]


def three_years(tmp_path: Path) -> tuple[World, str]:
    w = world(tmp_path)
    bars(w, "S", {d: ("10.00" if d < date(2022, 3, 4) else "5.00") for d in months()})
    action(w, "S", date(2021, 6, 4), CorporateActionKind.DIVIDEND, "0.50")
    action(w, "S", date(2022, 3, 4), CorporateActionKind.SPLIT, "2")
    action(w, "S", date(2023, 6, 4), CorporateActionKind.DIVIDEND, "2.00")
    config = SimConfig(
        ("S",), date(2021, 1, 1), D("1000"), D("100"), 1,
        strategy={"kind": "target_weights", "weights": {"S": "1"}},
    )  # fmt: skip
    w.sim.create("p", "Test", config, NOW)
    return w, "p"


def test_three_year_run_reconciles_to_hand_computed_values(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    res = w.sim.advance(pid)
    assert (res.days, res.last_day) == (36, date(2023, 12, 4))
    st = w.ledger.state(pid)
    # Deposits: 1000 + 36 * 100 = 4600. Shares (bought at 10 before the 2022-03-04 split):
    #   Jan 2021: instalment 100 as free savings plan 10 sh, start capital 1000 as normal
    #   order (fee 1.00) 999/10 = 99.9 -> 109.9; Feb-May +4*10 = 149.9; Jun 2021 dividend
    #   149.9 * 0.50 = 74.95 (below the 1000 allowance, no tax), reinvested: fee 1.00,
    #   73.95/10 = 7.395 sh, plus the instalment 10 sh -> 167.295; Jul-Dec +60 = 227.295;
    #   Jan-Feb 2022 +20 = 247.295; split 2:1 -> 494.59, +100/5 = 20 -> 514.59;
    #   Apr-Dec +9*20 = 694.59; Jan-May 2023 +100 = 794.59 sh.
    # 2023-06-04 dividend 794.59 * 2.00 = 1589.18; allowance 1000 -> base 589.18;
    #   KapESt 25 % = 147.295 -> 147.30; Soli 5.5 % = 8.1015 -> 8.10; tax 155.40; net 1433.78.
    #   Reinvest: fee 1.00, 1432.78 / 5 = 286.556 sh, +20 (savings), Jul-Dec +120
    #   -> 794.59 + 286.556 + 20 + 120 = 1221.146 sh.
    assert st.positions() == {"S": D("1221.146")}
    assert st.cash == {"EUR": D("0.00")}
    events = w.ledger.events(pid)
    taxes = {e.kind: e.amount.amount for e in events if isinstance(e, TaxPaid)}
    assert taxes == {"kapest": D("147.30"), "soli": D("8.10")}
    assert sum(e.amount.amount for e in events if isinstance(e, Fee)) == D("3.00")
    assert sum(e.amount.amount for e in events if isinstance(e, Deposit)) == D("4600.00")
    assert sum(1 for e in events if isinstance(e, Split)) == 1
    # Cash in 4600 + 74.95 + 1589.18 - tax 155.40 = cost basis of all lots, which include
    # all three 1.00 buy fees (§ 20 Abs. 4 Satz 1 EStG).
    assert sum(x.cost for x in st.lots) == D("6108.73")
    with w.sim.db.connect() as c:
        snap = c.execute(text("select total_cents, cash_cents from valuation_snapshot "
                              "order by day desc limit 1")).one()  # fmt: skip
        n = c.execute(text("select count(*) from valuation_snapshot")).scalar()
    assert (snap[0], snap[1], n) == (610573, 0, 36)  # 1221.146 * 5.00 = 6105.73
    assert w.ledger.rebuild(pid).to_dict() == st.to_dict()


def snapshot(w: World, pid: str) -> tuple[list[Any], list[Any]]:
    ev = [(type(e).__name__, e.event_time.isoformat(), encode_event(e), e.decision_id)
          for e in w.ledger.events(pid)]  # fmt: skip
    return ev, list_decisions(w.engine, pid)


def test_deterministic_and_continuation_appends(tmp_path: Path) -> None:
    a, pa = three_years(tmp_path / "a")
    a.sim.advance(pa)
    b, pb = three_years(tmp_path / "b")
    b.sim.advance(pb)
    assert snapshot(a, pa) == snapshot(b, pb)
    # Backtest to mid-2022, later continuation to the end of the data: same ledger.
    c, pc = three_years(tmp_path / "c")
    first = c.sim.backtest(pc, date(2022, 6, 30))
    mid = c.ledger.events(pc)
    assert first.last_day == date(2022, 6, 4)
    again = c.sim.advance(pc, date(2022, 6, 30))
    assert (again.days, again.events) == (0, 0)  # never reset, nothing re-run
    c.sim.advance(pc)
    assert c.ledger.events(pc)[: len(mid)] == mid  # continuation appends
    assert snapshot(c, pc) == snapshot(a, pa)


def test_dividend_payout_and_split_modes(tmp_path: Path) -> None:
    for mode, share in [
        (DividendMode.PAYOUT, "0"),
        (DividendMode.SPLIT, "0.5"),
    ]:
        w = world(tmp_path / mode.value)
        bars(w, "S", {date(2021, 1, 4): "10.00", date(2021, 2, 4): "10.00"})
        action(w, "S", date(2021, 2, 4), CorporateActionKind.DIVIDEND, "0.50")
        cfg = SimConfig(
            ("S",), date(2021, 1, 1), D("1500"), dividend_mode=mode, reinvest_share=D(share),
            strategy={"kind": "target_weights", "weights": {"S": "1"}},
        )  # fmt: skip
        w.sim.create("p", "t", cfg, NOW)
        w.sim.advance("p")
        # 1500 at 10 (fee 1.00): (1500-1)/10 = 149.9 sh; dividend 149.9 * 0.50 = 74.95
        st = w.ledger.state("p")
        out = sum(e.amount.amount for e in w.ledger.events("p") if isinstance(e, Withdrawal))
        if mode is DividendMode.PAYOUT:
            assert (out, st.positions()["S"]) == (D("74.95"), D("149.9"))
        else:
            # reinvest 37.48 (74.95 * 0.5 half-even 37.475 -> 37.48), payout 37.47
            # fee 1.00 -> 36.48 / 10 = 3.648 sh
            assert out == D("37.47") and st.positions()["S"] == D("153.548")
        assert not any(d.outcome == "rejected" for d in list_decisions(w.engine, "p"))


def test_foreign_dividend_books_withholding_and_pays_net(tmp_path: Path) -> None:
    w = world(tmp_path)
    w.ledger.add_instrument(Instrument("U", InstrumentType.STOCK, "EUR", dividend_country="US"))
    bars(w, "U", {date(2021, 1, 4): "10.00", date(2021, 2, 4): "10.00"})
    action(w, "U", date(2021, 2, 4), CorporateActionKind.DIVIDEND, "0.50")
    cfg = SimConfig(
        ("U",), date(2021, 1, 1), D("1500"), dividend_mode=DividendMode.PAYOUT,
        strategy={"kind": "target_weights", "weights": {"U": "1"}},
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    # 149.9 sh * 0.50 = 74.95 gross; US 15 % = 11.2425 -> 11.24 withheld; net 63.71.
    # Income 74.95 is inside the Sparer-Pauschbetrag: no German tax, credit waits in the pot.
    div = next(e for e in w.ledger.events("p") if isinstance(e, DividendPaid))
    assert (div.gross.amount, div.withholding.amount, div.net.amount) == (
        D("74.95"),
        D("11.24"),
        D("63.71"),
    )
    out = sum(e.amount.amount for e in w.ledger.events("p") if isinstance(e, Withdrawal))
    assert out == D("63.71")
    assert not any(isinstance(e, TaxPaid) for e in w.ledger.events("p"))


def test_missing_and_stale_prices_stop_the_trade_with_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = world(tmp_path, ("A", "B"))
    d1, d2, d3, d4 = date(2021, 1, 4), date(2021, 1, 20), date(2021, 1, 22), date(2021, 2, 20)
    bars(w, "A", {d1: "10.00", d2: "10.00"})
    bars(w, "B", {d2: "20.00", d3: "20.00", d4: "20.00"})  # B: no bar on 01-04
    scripted(w, monkeypatch, {
        d1: [Proposal("A", Side.BUY, amount=D("500")), Proposal("B", Side.BUY, amount=D("500"))],
        d3: [Proposal("A", Side.BUY, amount=D("100"))],  # A's last bar is 2 days old
        d4: [Proposal("A", Side.BUY, amount=D("100"))],  # A's last bar is 31 days old
    })  # fmt: skip
    w.sim.create("p", "t", SimConfig(("A", "B"), date(2021, 1, 1), D("1000")), NOW)
    w.sim.advance("p")
    ds = list_decisions(w.engine, "p")
    got = [(d.day.isoformat(), d.payload["instrument_id"], d.reason_key) for d in ds]
    assert got == [
        ("2021-01-04", "A", None),
        ("2021-01-04", "B", "price_missing"),
        ("2021-01-22", "A", "price_stale"),
        ("2021-02-20", "A", "price_missing"),  # older than the 5-day limit: missing, not stale
    ]
    # Only real bar prices were ever traded at; the rejected orders left no events.
    assert [e.price for e in w.ledger.events("p") if isinstance(e, Buy)] == [D("10.00")]
    with w.sim.db.connect() as c:
        rows = c.execute(text("select day, unpriced from valuation_snapshot order by day")).all()
    result = TestClient(create_app(tmp_path)).get("/api/portfolios/p/performance").json()
    assert "performance.price_stale" in result["valuations"][2]["flags"]
    assert result["valuations"][3]["value"] is None
    assert result["metrics"]["twr"] is None
    # A is valued at its last known close while stale, and unpriced once the bar is too old.
    assert [(r[0], r[1]) for r in rows] == [
        ("2021-01-04", 0), ("2021-01-20", 0), ("2021-01-22", 0), ("2021-02-20", 1),
    ]  # fmt: skip


class Scripted:
    ref = "scripted@1"

    def __init__(self, script: dict[date, list[Proposal]]) -> None:
        self.script = script

    def observe(self, ctx: StepContext) -> None:
        self.ctx = ctx

    def propose(self) -> list[Proposal]:
        return self.script.get(self.ctx.day, [])

    def explain(self) -> None:
        return None


def scripted(w: World, monkeypatch: pytest.MonkeyPatch, script: dict[date, list[Proposal]]) -> None:
    monkeypatch.setattr("foliosimlab.sim.engine.make_strategy", lambda spec: Scripted(script))


def test_sell_taxes_and_guardrails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world(tmp_path)
    d1, d2, d3 = date(2021, 3, 1), date(2021, 4, 1), date(2021, 5, 3)
    bars(w, "S", {d1: "10.00", d2: "25.00", d3: "25.00"})
    scripted(w, monkeypatch, {
        d1: [Proposal("S", Side.BUY, amount=D("2000"))],
        d2: [
            Proposal("S", Side.SELL, quantity=D("100")),
            Proposal("S", Side.SELL, quantity=D("500")),  # more than held: no short selling
            Proposal("S", Side.BUY, amount=D("1000000")),  # more than the cash
            Proposal("X", Side.BUY, amount=D("10")),  # outside the universe
        ],
    })  # fmt: skip
    w.sim.create("p", "t", SimConfig(("S",), date(2021, 3, 1), D("10000")), NOW)
    w.sim.advance("p")
    # Buy: fee 1.00, 1999/10 = 199.9 sh, cost 1999 + 1 fee = 2000.00. Sell 100 @ 25: lot cost
    # 2000 * 100/199.9 = 1000.50, proceeds 2500 - 1 fee = 2499, gain 1498.50 - 801 allowance
    # = 697.50: KapESt 174.375 -> 174.38, Soli 9.5909 -> 9.59.
    # Cash: 10000 - 1999 - 1 + 2500 - 1 - 183.97 = 10315.03.
    st = w.ledger.state("p")
    assert st.cash == {"EUR": D("10315.03")} and st.positions() == {"S": D("99.9")}
    assert [(d.outcome, d.reason_key) for d in list_decisions(w.engine, "p")] == [
        ("executed", None),
        ("executed", None),
        ("rejected", "guardrail_no_short"),
        ("rejected", "insufficient_cash"),
        ("rejected", "instrument_not_in_universe"),
    ]
    assert sum(1 for e in w.ledger.events("p") if isinstance(e, Sell)) == 1
    # Buy fee 1.00 entered the lot cost (1999 above), sell fee 1.00 reduced the proceeds:
    # no unattributed-fee flag in a run with broker fees (§ 20 Abs. 4 Satz 1 EStG).
    assert [r.proceeds for r in st.realised] == [D("2499.00")]


def test_max_position_weight_guardrail(tmp_path: Path) -> None:
    w = world(tmp_path, ("A", "B"))
    bars(w, "A", {date(2021, 1, 4): "10.00"})
    bars(w, "B", {date(2021, 1, 4): "10.00"})
    cfg = SimConfig(
        ("A", "B"), date(2021, 1, 1), D("1000"), max_position_weight=D("0.5"),
        strategy={"kind": "target_weights", "weights": {"A": "0.8", "B": "0.2"}},
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    got = [(d.payload["instrument_id"], d.reason_key) for d in list_decisions(w.engine, "p")]
    assert got == [("A", "guardrail_max_position_weight"), ("B", None)]


def test_config_validation_and_not_modelled() -> None:
    with pytest.raises(SimNotModelled):
        SimConfig(("S",), date(2021, 1, 1), D("1"), execution=Execution.NEXT_OPEN)
    with pytest.raises(ValueError):
        SimConfig(("S",), date(2021, 1, 1), D("1"), savings_day=0)
    cfg = SimConfig(("S",), date(2021, 1, 1), D("1"), D("5"), 31, max_position_weight=D("0.4"))
    assert SimConfig.from_dict(cfg.to_dict()) == cfg


def test_savings_day_clamped_and_catches_up(tmp_path: Path) -> None:
    w = world(tmp_path)
    # Due 2021-02-28 (clamped from 31) but the only February bar is Mar 1: paid there with March's.
    bars(w, "S", {date(2021, 1, 29): "10.00", date(2021, 3, 2): "10.00"})
    cfg = SimConfig(("S",), date(2021, 1, 1), D("0"), D("100"), 31)
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    keys = [e.causation_id for e in w.ledger.events("p") if isinstance(e, Deposit)]
    assert keys == ["savings:2021-01", "savings:2021-02"]  # March's due date 03-31 is not reached


def test_api_backtest_job_progress_and_continuation(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    InstrumentMaster(engine).upsert(MasterInstrument("S", "Test S", "EUR", DataType.EQUITY))
    store = MarketStore(tmp_path)
    store.write_bars([Bar("S", d, D("10.00"), None, None, "t", "t") for d in months()[:12]], NOW)
    client = TestClient(create_app(tmp_path))
    body: dict[str, Any] = {
        "name": "Demo",
        "config": {
            "instruments": ["S"], "start_date": "2021-01-01", "start_capital": "1000",
            "savings_amount": "100", "strategy": {"kind": "target_weights", "weights": {"S": "1"}},
        },
        "end": "2021-06-30",
    }  # fmt: skip

    def wait(job_id: str) -> dict[str, object]:
        for _ in range(200):
            j: dict[str, object] = client.get(f"/api/jobs/{job_id}").json()
            if j["state"] != "running":
                return j
            time.sleep(0.05)
        raise AssertionError("job did not finish")

    r = client.post("/api/backtests", json=body)
    assert r.status_code == 202
    job = wait(r.json()["job_id"])
    assert (job["state"], job["done_days"], job["total_days"]) == ("done", 6, 6)
    pid = job["portfolio_id"]
    p = client.get(f"/api/portfolios/{pid}").json()
    assert p["last_day"] == "2021-06-04" and p["positions"] == [
        {"instrument_id": "S", "quantity": "159.900000"}  # 1.00 fee on start capital
    ]
    assert p["cash"] == {"EUR": "0.00"} and p["total_value"] == "1599.00"
    listed = client.get("/api/portfolios").json()
    assert (listed[0]["portfolio_id"], listed[0]["name"]) == (pid, p["name"])
    holdings = client.get(f"/api/portfolios/{pid}/holdings").json()
    assert holdings[0]["cost"] == "1600.00"
    assert D(holdings[0]["value"]) == D("1599.00")
    assert sum(D(lot["cost"]) for lot in holdings[0]["lots"]) == D("1600.00")
    journal = client.get(f"/api/portfolios/{pid}/journal").json()
    assert journal[0]["type"] == "Deposit"
    assert any(event["type"] == "Buy" for event in journal)
    assert client.get("/api/portfolios/unknown/holdings").status_code == 404
    assert client.get("/api/portfolios/unknown/journal").status_code == 404
    # Continuation to the latest data appends to the same portfolio.
    job2 = wait(client.post(f"/api/portfolios/{pid}/advance", json={}).json()["job_id"])
    assert (job2["state"], job2["total_days"], job2["last_day"]) == ("done", 6, "2021-12-04")
    assert client.get(f"/api/portfolios/{pid}").json()["positions"][0]["quantity"] == "219.900000"
    assert len(client.get(f"/api/portfolios/{pid}/decisions").json()) == 13  # start day: two orders
    assert client.post("/api/portfolios/nope/advance", json={}).status_code == 404
    assert client.get("/api/jobs/nope").status_code == 404
    bad = {**body, "config": {**body["config"], "instruments": ["Z"]}}
    assert client.post("/api/backtests", json=bad).status_code == 422
    bad = {**body, "config": {**body["config"], "execution": "next_open"}}
    assert client.post("/api/backtests", json=bad).status_code == 422


def test_performance_and_comparison(tmp_path: Path) -> None:
    w = world(tmp_path)
    d1, d2 = date(2021, 1, 4), date(2021, 1, 5)
    bars(w, "S", {d1: "10", d2: "20"})
    cfg = SimConfig(
        ("S",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    for pid in ("p", "q"):
        w.sim.create(pid, pid, cfg, NOW)
        w.sim.advance(pid)
    client = TestClient(create_app(tmp_path))
    result = client.get("/api/portfolios/p/performance").json()
    assert result["valuations"][0]["value"] == "999.00"
    assert result["valuations"][1]["value"] == "1998.00"
    # 99.9 shares (999.00 after the buy fee of 1) at 20 = 1998. Gain: 1998 - sell fee 1
    # (§ 20 Abs. 4 Satz 1 EStG) - cost 1000 incl. buy fee = 997; 2021 allowance 801: base 196.
    # 25 % = 49.00, solidarity 5.5 % = 2.695 -> 2.70. 1998 - 51.70 - 1 = 1945.30.
    assert result["valuations"][1]["net_liquidation_value"] == "1945.30"
    assert D(result["metrics"]["twr"]) == D("0.998")  # 1998 / 1000 paid in - 1
    assert result["risk_free_source"] == "zero_no_ecb_rate"
    compare = client.get("/api/compare?ids=p,q").json()["portfolios"]
    assert D(compare[0]["series"][0]["value"]) == D("0.999")  # first day: the buy fee of 1
    assert D(compare[1]["series"][1]["value"]) == D("1.998")
    assert client.get("/api/portfolios/unknown/performance").status_code == 404


def test_history_applies_a_split_from_two_providers_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = world(tmp_path)
    bars(w, "S", {date(2021, 1, 4): "100", date(2021, 2, 4): "50"})
    w.store.write_actions(
        [
            CorporateAction(
                "S", date(2021, 2, 4), CorporateActionKind.SPLIT, D("2"), provider, "t:split"
            )
            for provider in ("csv", "yahoo")
        ],
        NOW,
    )
    seen: dict[date, list[tuple[date, D]]] = {}

    class Recording(Scripted):
        def observe(self, ctx: StepContext) -> None:
            super().observe(ctx)
            seen[ctx.day] = ctx.history("S")

    monkeypatch.setattr("foliosimlab.sim.engine.make_strategy", lambda spec: Recording({}))
    w.sim.create("p", "Test", SimConfig(("S",), date(2021, 1, 1), D("1000")), NOW)
    w.sim.advance("p")
    assert seen[date(2021, 2, 4)] == [(date(2021, 1, 4), D("50")), (date(2021, 2, 4), D("50"))]


def test_resumed_run_keeps_the_tax_basis_booked_before_the_split_fix(tmp_path: Path) -> None:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR"))  # no Teilfreistellung
    days = {date(2023, 1, 2): "100", date(2023, 12, 29): "55", date(2024, 1, 2): "55"}
    bars(w, "F", days)
    w.store.write_actions(
        [
            CorporateAction(
                "F", date(2023, 7, 3), CorporateActionKind.SPLIT, D("2"), provider, "t:split"
            )
            for provider in ("csv", "yahoo")
        ],
        NOW,
    )
    w.sim.create("p", "Test", SimConfig(("F",), date(2023, 1, 1), D("1000")), NOW)
    w.sim.advance("p", date(2023, 12, 29))
    # A portfolio last simulated by v1.1.5 has no stored marker: its next run takes the year
    # of the last simulated day, so only later years use the corrected calculation.
    with w.sim.db.begin() as c:
        c.execute(text("UPDATE sim_portfolio SET config=json_remove(config, '$.split_rules_from'), "
                       "last_day='2024-01-02'"))  # fmt: skip
    assert w.sim.split_rules_from("p") == 2024
    assert fund_prices(w.store, 2024)("F", 2023) == (
        D("25"),
        D("55"),
        date(2023, 1, 2),
    )  # as booked
    assert fund_prices(w.store, 2023)("F", 2023) == (D("50"), D("55"), date(2023, 1, 2))
    w.sim.advance("p")
    assert w.sim.split_rules_from("p") == 2024  # stored: stays after the clock moves on
    # A counterfactual branch taxes the shared history the same way, not by its own fork year.
    branch = fork(w.engine, w.store, "p", date(2023, 12, 29), Alternative("replay"))
    assert branch.sim.split_rules_from("p") == 2024
    branch.engine.dispose()


def test_new_portfolio_uses_the_corrected_rules_in_every_year(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    assert w.sim.split_rules_from(pid) == 0
    w.sim.advance(pid, date(2022, 6, 4))
    w.sim.advance(pid)
    assert w.sim.split_rules_from(pid) == 0


def test_resumed_run_books_no_correction_for_credit_booked_before_the_fix(tmp_path: Path) -> None:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("U", InstrumentType.STOCK, "EUR", dividend_country="US"))
    days = [date(2021, m, 4) for m in (1, 2, 3)]
    bars(w, "U", {d: "10.00" for d in days})
    for d in days[1:]:
        action(w, "U", d, CorporateActionKind.DIVIDEND, "10.00")
    cfg = SimConfig(
        ("U",), date(2021, 1, 1), D("1500"), dividend_mode=DividendMode.PAYOUT,
        church_tax_rate=D("0.09"), freistellungsauftrag_share=D("0"),
        strategy={"kind": "target_weights", "weights": {"U": "1"}},
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    # As left before the fix: February dividend booked with the full credit, no marker.
    w.sim.store_credit_rules_from("p", date.max)
    w.sim.advance("p", days[1])
    with w.sim.db.begin() as c:
        c.execute(
            text("UPDATE sim_portfolio SET config=json_remove(config, '$.credit_rules_from')")
        )
    old = w.ledger.events("p")
    # 149.9 sh * 10 = 1499 gross, 224.85 withheld: 1499 * 0.25 / 1.0225 = 366.50, less 224.85
    assert [e.amount.amount for e in old if isinstance(e, TaxPaid)][0] == D("141.65")
    assert w.sim.credit_rules_from("p") == date(2021, 2, 5)

    w.sim.advance("p")
    events = w.ledger.events("p")
    assert events[: len(old)] == old
    # Only March is new: cumulative (749.50 - 224.85) / 1.0225 = 513.11 (statute, second
    # dividend) less the booked 224.85 = 288.26; booked 288.26 - 141.65 = 146.61. A
    # correction of February would add 4.94 (booked 151.55 instead of 146.61).
    new = [e for e in events[len(old) :] if isinstance(e, TaxPaid) and e.kind == "kapest"]
    assert [e.amount.amount for e in new] == [D("146.61")]
    assert w.sim.credit_rules_from("p") == date(2021, 2, 5)  # stored
    state = w.ledger.state("p").to_dict()
    assert w.ledger.rebuild("p").to_dict() == state
    branch = fork(w.engine, w.store, "p", days[1], Alternative("replay"))
    assert branch.sim.credit_rules_from("p") == date(2021, 2, 5)
    branch.sim.advance("p", days[2])  # re-simulates the old February day and March
    assert [encode_event(e) for e in branch.sim.ledger.events("p")] == [
        encode_event(e) for e in events
    ]
    branch.engine.dispose()
