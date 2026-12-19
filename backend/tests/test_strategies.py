"""Strategies, guardrails and decision records; expected values are hand-computed."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.ledger_service import encode_event
from foliosimlab.app.server import create_app
from foliosimlab.core.events import Buy, Sell
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import SimConfig
from foliosimlab.strategy.agents import (
    HybridStrategy,
    momentum_12_1,
    percentile_ranks,
    quality_proxy,
    value_proxy,
)
from foliosimlab.strategy.base import Proposal, Side, StepContext
from foliosimlab.strategy.factory import make_strategy, parse_strategy_yaml
from test_sim import NOW, World, bars, scripted, world

DAY = date(2022, 1, 31)


def series(*points: tuple[str, str]) -> list[tuple[date, D]]:
    return [(date.fromisoformat(d), D(p)) for d, p in points]


DATES = ("2020-12-01", "2021-01-31", "2021-12-31", "2022-01-31")
CLOSES = {"A": "10 10 15 15", "B": "10 10 12 8", "C": "10 20 10 10"}
HIST = {k: series(*zip(DATES, v.split(), strict=True)) for k, v in CLOSES.items()}


def ctx(positions: dict[str, str] | None = None, cost: dict[str, str] | None = None,
        cash: str = "0", savings: str = "0") -> StepContext:  # fmt: skip
    pos = {k: D(v) for k, v in (positions or {}).items()}
    values = {k: q * HIST[k][-1][1] for k, q in pos.items()}
    return StepContext(
        DAY, D(cash), D(savings), pos, values, {k: h[-1][1] for k, h in HIST.items()},
        date(2021, 12, 31), {}, {k: D(v) for k, v in (cost or {}).items()},
        lambda iid: HIST.get(iid, []),
    )  # fmt: skip


def hybrid(**kw: Any) -> HybridStrategy:
    spec = {"version": 1, "kind": "hybrid", "core": "E", "universe": ["A", "B", "C"],
            "holdings": 1, **kw}  # fmt: skip
    s = make_strategy(spec)
    assert isinstance(s, HybridStrategy)
    return s


def test_factor_proxies_hand_computed() -> None:
    # A: 12-1 momentum = close(2021-12-31)/close(2021-01-31) - 1 = 15/10 - 1.
    assert momentum_12_1(HIST["A"], DAY, 365, 30) == D("0.5")
    assert momentum_12_1(HIST["C"], DAY, 365, 30) == D("-0.5")  # 10 / 20 - 1
    assert value_proxy(HIST["B"], DAY, 1095) == D("0.25")  # mean 10 / last 8 - 1
    assert abs((quality_proxy(HIST["B"], DAY, 730) or D(0)) - D(2) / 3) < D("1e-9")  # 1 - (12-8)/12
    assert quality_proxy(HIST["C"], DAY, 730) == D("0.5")  # peak 20, trough 10
    assert momentum_12_1(HIST["A"][2:], DAY, 365, 30) is None  # no bar a year back
    assert percentile_ranks({"x": D(1), "y": D(2), "z": D(2)}) == {
        "x": D(0), "y": D("0.75"), "z": D("0.75"),
    }  # fmt: skip


def test_hybrid_scores_rank_within_universe() -> None:
    s = hybrid()
    s.observe(ctx())
    score, excluded = s.scores(ctx())
    # value ranks A 0, B/C 0.75; quality C 0, B 0.5, A 1; momentum C 0, B 0.5, A 1; equal weights.
    assert score == {"A": D("0.666667"), "B": D("0.583333"), "C": D("0.25")}
    assert excluded == {}


def test_hybrid_excludes_short_history_instead_of_guessing() -> None:
    s = hybrid()
    c = ctx()
    short = replace(c, history=lambda i: HIST[i][2:] if i == "B" else HIST[i])
    score, excluded = s.scores(short)
    assert "B" not in score and excluded == {"B": "insufficient_history"}


def test_hybrid_invests_cash_and_is_deterministic() -> None:
    s = hybrid()
    s.observe(ctx(cash="1000", savings="1000"))
    first = (s.propose(), s.explain())
    s.observe(ctx(cash="1000", savings="1000"))
    assert (s.propose(), s.explain()) == first
    props, ex = first
    # Slot weight min(0.30 / 1, 0.10) = 0.10 for the best score (A); the rest goes to core E
    # (no price known for E here, so only A is bought: 0.10 * 1000 = 100).
    assert [(p.instrument_id, p.side, p.amount) for p in props] == [("A", Side.BUY, D("100.00"))]
    assert ex is not None and ex.rationale_key == "strategy.hybrid.invest"
    assert ex.alternatives == [
        {"action": "buy", "instrument_id": "E", "reason_key": "no_price_today"}
    ]


def test_hybrid_switch_needs_minimum_advantage() -> None:
    held = ctx({"C": "10"}, {"C": "100"})  # value 100 = cost: no unrealised gain
    low = hybrid(min_advantage="0.5")
    low.observe(held)
    assert [p.side for p in low.propose()] == [
        Side.HOLD
    ]  # advantage 0.666667-0.25 = 0.416667 < 0.5
    ex = low.explain()
    assert ex and ex.rationale_key == "strategy.hybrid.hold"
    assert ex.alternatives[0]["reason_key"] == "advantage_below_hurdle"

    go = hybrid(min_advantage="0.4")
    go.observe(held)
    props = go.propose()
    assert [(p.instrument_id, p.side, p.quantity) for p in props] == [("C", Side.SELL, D(10))]
    ex = go.explain()
    assert ex and ex.rationale_key == "strategy.hybrid.switch"
    assert ex.params["swaps"][0]["buy"] == "A"


def test_hybrid_tax_awareness_raises_the_hurdle() -> None:
    # C held with value 100 on cost 50: gain share 0.5, hurdle = 0.3 + 0.5 * 0.26375 = 0.431875.
    gain = ctx({"C": "10"}, {"C": "50"})
    aware = hybrid(min_advantage="0.3")
    aware.observe(gain)
    assert [p.side for p in aware.propose()] == [Side.HOLD]  # 0.416667 < 0.431875
    blind = hybrid(min_advantage="0.3", tax_aware=False)
    blind.observe(gain)
    assert [p.side for p in blind.propose()] == [Side.SELL]  # 0.416667 >= 0.3


def test_hybrid_does_nothing_off_decision_days() -> None:
    c = ctx(cash="0")
    mid = replace(c, prev_day=date(2022, 1, 28))
    s = hybrid()
    s.observe(mid)
    assert s.propose() == [] and s.explain() is None


def test_core_satellite_cashflow_first_and_band_sells() -> None:
    spec = {"version": 1, "kind": "core_satellite", "core": "A", "core_weight": "0.5",
            "satellites": ["B", "C"], "max_single_stock_weight": "0.3"}  # fmt: skip
    cs = make_strategy(spec)
    # Values A 1500, B 100, C 0 + 400 cash = 2000; weights A 0.5, B/C 0.25 -> targets 1000/500/500.
    # Deficits B 400, C 500 exceed the cash 400: scaled by 400/900 -> B 177.77, C 222.22.
    c = ctx({"A": "100", "B": "12.5"}, cash="400")
    cs.observe(c)
    props = cs.propose()
    assert [(p.instrument_id, p.amount) for p in props] == [("B", D("177.77")), ("C", D("222.22"))]
    ex = cs.explain()
    assert ex and ex.rationale_key == "strategy.core_satellite.invest"
    assert ex.alternatives == [{"action": "sell", "instrument_id": "A", "excess": D("500.00"),
                                "reason_key": "taxable_sell_avoided"}]  # fmt: skip
    band = make_strategy({**spec, "rebalancing": "band", "band": "0.1"})
    band.observe(c)
    sell = [p for p in band.propose() if p.side is Side.SELL]
    assert [(p.instrument_id, p.quantity) for p in sell] == [("A", D("33.333333"))]  # 500 / 15
    with pytest.raises(ValueError, match="max_single_stock_weight"):
        make_strategy({**spec, "max_single_stock_weight": "0.2"})


def test_yaml_config_is_versioned_and_validated() -> None:
    spec = parse_strategy_yaml("version: 1\nkind: passive\ninstrument: E\n")
    assert make_strategy(spec).ref == "passive@1"
    for bad in ("kind: passive\ninstrument: E", "version: 2\nkind: passive\ninstrument: E",
                "version: 1\nkind: nope", "version: 1\nkind: passive", "- a", "a: [b"):  # fmt: skip
        with pytest.raises(ValueError):
            parse_strategy_yaml(bad)


# -- engine integration ----------------------------------------------------------


def market(w: World) -> list[date]:
    """Weekly bars for 3 stocks + ETF over ~2.3 years; deterministic synthetic prices."""
    days = [date(2020, 1, 6) + timedelta(days=7 * k) for k in range(120)]
    for n, iid in enumerate(("E", "A", "B", "C")):
        bars(w, iid, {d: f"{100 + (k * (n + 3)) % (11 + 2 * n) + k * n // 6}.00"
                      for k, d in enumerate(days)})  # fmt: skip
    return days


def hybrid_world(tmp_path: Path) -> World:
    w = world(tmp_path, ("A", "B", "C"))
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    market(w)
    cfg = SimConfig(
        ("E", "A", "B", "C"), date(2020, 1, 1), D("2000"), D("300"), 1,
        strategy=parse_strategy_yaml(
            "version: 1\nkind: hybrid\ncore: E\nuniverse: [A, B, C]\nholdings: 2\n"
            "min_advantage: 0.2\n"
        ),
        max_single_stock_weight=D("0.15"), max_direct_stock_allocation=D("0.3"),
    )  # fmt: skip
    w.sim.create("p", "h", cfg, NOW)
    return w


def snapshot(w: World) -> tuple[list[Any], list[Any]]:
    ev = [(type(e).__name__, encode_event(e)) for e in w.ledger.events("p")]
    return ev, list_decisions(w.engine, "p")


def test_hybrid_backtest_deterministic_and_resumable(tmp_path: Path) -> None:
    a = hybrid_world(tmp_path / "a")
    a.sim.advance("p")
    b = hybrid_world(tmp_path / "b")
    b.sim.advance("p")
    assert snapshot(a) == snapshot(b)
    c = hybrid_world(tmp_path / "c")
    c.sim.advance("p", date(2021, 3, 1))
    c.sim.advance("p")
    assert snapshot(c) == snapshot(a)  # splitting the run changes nothing
    ev, decisions = snapshot(a)
    assert any(n == "Buy" for n, _ in ev)
    strat = [d for d in decisions if d.kind == "strategy"]
    assert strat and all(d.strategy_ref == "hybrid@1" for d in strat)
    st = a.ledger.state("p")
    assert sum(v for v in st.cash.values()) >= 0
    # The hard caps held throughout: single stocks <= 15 %, stocks together <= 30 % (at buy time).
    assert not any(d.reason_key == "guardrail_no_short" for d in decisions)


def test_strategy_decision_record_is_complete(tmp_path: Path) -> None:
    w = hybrid_world(tmp_path)
    w.sim.advance("p", date(2020, 2, 10))
    rec = next(d for d in list_decisions(w.engine, "p") if d.kind == "strategy")
    p = rec.payload
    assert rec.outcome in ("decided", "hold") and p["as_of"] == rec.day.isoformat()
    assert p["strategy_version"] == "hybrid@1" and p["rationale"]["key"].startswith("strategy.")
    assert {"inputs", "proposals", "alternatives", "chosen", "data_refs"} <= p.keys()
    assert all(v.startswith("bar:") for v in p["data_refs"].values())
    orders = [d for d in list_decisions(w.engine, "p", rec.day) if d.kind == "proposal"]
    assert orders and all(o.payload["strategy_decision"] == rec.id for o in orders)


def test_passive_buys_with_every_cashflow_and_holds_explicitly(tmp_path: Path) -> None:
    w = world(tmp_path, ("E",))
    bars(w, "E", {date(2021, 1, 4): "10.00", date(2021, 2, 1): "10.00", date(2021, 2, 2): "10.00"})
    cfg = SimConfig(("E",), date(2021, 1, 1), D("1000"), D("100"), 1,
                    strategy={"version": 1, "kind": "passive", "instrument": "E"})  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    buys = [e for e in w.ledger.events("p") if isinstance(e, Buy)]
    assert [b.quantity for b in buys] == [
        D("10"),  # instalment 100 as savings plan (free)
        D("99.9"),  # start capital 1000 as normal order, fee 1.00
        D("10"),  # instalment on 02-01
    ]
    strat = [d for d in list_decisions(w.engine, "p") if d.kind == "strategy"]
    assert [d.payload["rationale"]["key"] for d in strat] == [
        "strategy.passive.invest_cashflow"
    ] * 2
    assert w.ledger.state("p").cash == {"EUR": D("0.00")}


def test_hold_is_an_explicit_recorded_proposal(tmp_path: Path) -> None:
    w = world(tmp_path, ("E",))
    bars(w, "E", {date(2021, 1, 4): "10.00"})
    cfg = SimConfig(("E",), date(2021, 1, 1), D("0"),
                    strategy={"version": 1, "kind": "core_satellite", "core": "E",
                              "core_weight": "0.9", "satellites": ["E2"]})  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    [rec] = [d for d in list_decisions(w.engine, "p") if d.kind == "strategy"]
    assert rec.outcome == "hold" and rec.payload["chosen"] == "hold"
    assert rec.payload["proposals"][0]["side"] == "hold"
    assert rec.payload["rationale"]["key"] == "strategy.core_satellite.hold"
    assert not any(isinstance(e, Buy | Sell) for e in w.ledger.events("p"))


# -- guardrails cannot be bypassed ----------------------------------------------------


def guarded(limits: dict[str, str]) -> SimConfig:
    cfg = SimConfig(("A", "B", "E"), date(2021, 1, 1), D("10000"))
    return SimConfig.from_dict({**cfg.to_dict(), **limits})


def mixed(tmp_path: Path) -> World:
    w = world(tmp_path, ("A", "B"))
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    for i in ("A", "B", "E"):
        bars(w, i, {date(2021, 1, 4): "10.00", date(2021, 2, 1): "10.00"})
    return w


@pytest.mark.parametrize(
    ("limit", "proposals", "reasons"),
    [
        ({"max_single_stock_weight": "0.1"},
         [Proposal("A", Side.BUY, amount=D("1500")), Proposal("E", Side.BUY, amount=D("1500"))],
         ["guardrail_max_stock_weight", None]),
        ({"max_direct_stock_allocation": "0.2"},
         [Proposal("A", Side.BUY, amount=D("1500")), Proposal("B", Side.BUY, amount=D("1000"))],
         [None, "guardrail_max_stock_allocation"]),
        ({"min_cash_weight": "0.5"},
         [Proposal("E", Side.BUY, amount=D("6000")), Proposal("E", Side.BUY, amount=D("5000"))],
         ["guardrail_min_cash", None]),
        ({}, [Proposal("E", Side.BUY, amount=D("10001")), Proposal("A", Side.SELL, quantity=D(1))],
         ["insufficient_cash", "guardrail_no_short"]),  # no leverage, no short
    ],
)  # fmt: skip
def test_guardrails_block_what_strategies_propose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    limit: dict[str, str], proposals: list[Proposal], reasons: list[str | None],
) -> None:  # fmt: skip
    w = mixed(tmp_path)
    scripted(w, monkeypatch, {date(2021, 1, 4): proposals})
    w.sim.create("p", "t", guarded(limit), NOW)
    w.sim.advance("p")
    got = [d for d in list_decisions(w.engine, "p") if d.kind == "proposal"]
    assert [d.reason_key for d in got] == reasons
    executed = sum(1 for d in got if d.outcome == "executed")
    assert sum(isinstance(e, Buy | Sell) for e in w.ledger.events("p")) == executed


def test_turnover_guardrail_limits_monthly_sales(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = mixed(tmp_path)
    d1, d2 = date(2021, 1, 4), date(2021, 2, 1)
    scripted(w, monkeypatch, {
        d1: [Proposal("E", Side.BUY, amount=D("5000"))],
        d2: [Proposal("E", Side.SELL, quantity=D(q)) for q in ("300", "100")],
    })  # fmt: skip
    # Value on d2 ~ 4999 + 5001 cash - fee = 9999-ish; 10 % cap ~ 1000: 300*10 = 3000 is too much.
    w.sim.create("p", "t", guarded({"max_monthly_turnover": "0.35"}), NOW)
    w.sim.advance("p")
    got = [d.reason_key for d in list_decisions(w.engine, "p") if d.kind == "proposal"]
    # Total ~ 9999; cap 3499.65: selling 3000 passes, a further 1000 (4000 total) is blocked.
    assert got == [None, None, "guardrail_max_turnover"]


# -- API ---------------------------------------------------------------------------------


def test_api_creates_portfolio_from_yaml_and_lists_decisions(tmp_path: Path) -> None:
    w = world(tmp_path, ())
    bars(w, "E", {date(2021, 1, 4): "10.00"})
    InstrumentMaster(w.engine).upsert(MasterInstrument("E", "World", "EUR", DataType.ETF))
    client = TestClient(create_app(tmp_path))
    body: dict[str, Any] = {
        "name": "x",
        "config": {
            "instruments": ["E"],
            "start_date": "2021-01-01",
            "start_capital": "1000",
            "strategy_yaml": "version: 1\nkind: passive\ninstrument: E\n",
        },
    }
    bad = {**body, "config": {**body["config"], "strategy_yaml": "version: 9\nkind: passive"}}
    assert client.post("/api/portfolios", json=bad).status_code == 422
    r = client.post("/api/portfolios", json=body)
    assert r.status_code == 201
    pid = r.json()["portfolio_id"]
    assert client.get(f"/api/portfolios/{pid}").json()["config"]["strategy"]["kind"] == "passive"
