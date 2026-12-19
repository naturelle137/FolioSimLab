"""Crisis rules (observe / review / act): golden tests on synthetic price paths.

Hand-computed: one stock S bought with the whole start capital (1001 EUR: 1.00 flat fee,
(1001 - 1) / 10 = 100 shares at 10.00), so the portfolio value is 100 * price and the
time-weighted index equals price / 10 while nothing else flows.
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.core.events import Buy, Sell
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.versions import add_version, list_versions
from foliosimlab.strategy.crisis import (
    CrisisRules,
    Level,
    PortfolioIndex,
    drawdown_of,
    evaluate,
    realised_volatility,
)
from foliosimlab.strategy.factory import make_strategy
from test_sim import NOW, World, bars, snapshot, world

D1, D2, D3, D4, D5, D6 = (date(2021, 1, d) for d in (4, 5, 6, 7, 8, 9))
TARGET = {"kind": "target_weights", "weights": {"S": "1"}}
DD = {"observe": "0.10", "review": "0.20", "act": "0.30"}


def crisis(**kw: Any) -> dict[str, Any]:
    return {**TARGET, "crisis": {"portfolio_drawdown": dict(DD), **kw}}


def run(tmp_path: Path, closes: list[str], strategy: dict[str, Any], capital: str = "1001",
        savings: str = "0", to: date | None = None) -> tuple[World, str]:  # fmt: skip
    w = world(tmp_path)
    days = [date(2021, 1, 4 + i) for i in range(len(closes))]
    bars(w, "S", dict(zip(days, closes, strict=True)))
    cfg = SimConfig(("S",), D1, D(capital), D(savings), 1, strategy=strategy)
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p", to)
    return w, "p"


def records(w: World, pid: str) -> list[DecisionRecord]:
    return [d for d in list_decisions(w.engine, pid) if d.kind == "crisis"]


# Values 1000, 1200 (peak), 1080 (dd 0.1), 960 (dd 0.2), 840 (dd 0.3), 1200 (recovered).
PATH = ["10", "12", "10.8", "9.6", "8.4", "12"]


def test_each_level_triggers_exactly_at_its_threshold(tmp_path: Path) -> None:
    w, pid = run(tmp_path, PATH, crisis())
    got = [(r.day, r.outcome, r.payload["previous_level"]) for r in records(w, pid)]
    assert got == [
        (D3, "observe", "none"),  # 1 - 1080/1200 = 0.1 exactly
        (D4, "review", "observe"),  # 1 - 960/1200 = 0.2 exactly
        (D5, "act", "review"),  # 1 - 840/1200 = 0.3 exactly
        (D6, "resolved", "act"),
    ]
    rec = records(w, pid)[0]
    m = rec.payload["metrics"]["portfolio_drawdown"]
    assert (m["value"], m["level"]) == ("0.1", "observe")
    assert rec.payload["rationale"] == {"key": "crisis.rationale.observe", "params": {}}
    assert rec.payload["unavailable"] == [] and rec.payload["action"] is None
    assert records(w, pid)[2].payload["action"] == "pause_buys"


def test_just_below_a_threshold_does_not_trigger(tmp_path: Path) -> None:
    # 10.81 -> value 1081, drawdown 1 - 1081/1200 = 0.0991666... < 0.10
    w, pid = run(tmp_path, ["10", "12", "10.81"], crisis())
    assert records(w, pid) == []


def test_observe_and_review_never_change_the_ledger(tmp_path: Path) -> None:
    mild = crisis()
    del mild["crisis"]["portfolio_drawdown"]["act"]  # no act level: only observe/review
    a, pa = run(tmp_path / "a", PATH, mild)
    b, pb = run(tmp_path / "b", PATH, TARGET)
    assert {r.outcome for r in records(a, pa)} >= {"observe", "review"}
    assert records(b, pb) == []
    assert snapshot(a, pa)[0] == snapshot(b, pb)[0]  # identical ledger events
    assert a.ledger.state(pa).to_dict() == b.ledger.state(pb).to_dict()


def test_act_pause_buys_keeps_cash_and_is_replayable(tmp_path: Path) -> None:
    # Savings 100/month on the first trading day of a month; prices fall 50 % in Feb.
    def monthly(t: Path, stop: date | None = None) -> tuple[World, str]:
        w = world(t)
        px = {date(2021, 1, 4): "10", date(2021, 2, 4): "5", date(2021, 3, 4): "5",
              date(2021, 4, 5): "5", date(2021, 5, 4): "10"}  # fmt: skip
        bars(w, "S", px)
        spec = crisis(act="pause_buys")
        cfg = SimConfig(("S",), date(2021, 1, 1), D("1001"), D("100"), 1, strategy=spec)
        w.sim.create("p", "t", cfg, NOW)
        if stop:
            w.sim.advance("p", stop)
        w.sim.advance("p")
        return w, "p"

    a, pa = monthly(tmp_path / "a")
    levels = [(r.day, r.outcome) for r in records(a, pa)]
    # Feb: index 0.5 (drawdown 0.5, act); May: price back at 10, the idle cash dilutes the
    # recovery, drawdown ~0.18 < 0.2: act ends (observe), buying resumes.
    assert levels == [(date(2021, 2, 4), "act"), (date(2021, 5, 4), "observe")]
    paused = [d for d in list_decisions(a.engine, pa)
              if d.kind == "proposal" and d.reason_key == "crisis_pause"]  # fmt: skip
    # Instalment part and other cash are separate orders from March on.
    assert [(d.day.month, d.payload["execution"]) for d in paused] == [
        (2, "savings_plan"),
        (3, "savings_plan"), (3, "order"),
        (4, "savings_plan"), (4, "order"),
    ]  # fmt: skip
    assert all(d.outcome == "rejected" and d.payload["side"] == "buy" for d in paused)
    st = a.ledger.state(pa)
    # January: instalment (free plan, 10 sh) and start capital (fee 1.00) are two buys;
    # nothing bought in Feb-Apr: 3 instalments stay cash; May invests the instalment and them.
    buys = [e for e in a.ledger.events(pa) if isinstance(e, Buy)]
    assert [e.event_time.date() for e in buys] == [date(2021, 1, 4)] * 2 + [date(2021, 5, 4)] * 2
    assert st.cash["EUR"] == D("0.00")  # May: 100 as savings plan + 300 as normal order
    # Replay: stopping mid-crisis and continuing gives the same ledger and decisions;
    # the ledger rebuilds from its events.
    b, pb = monthly(tmp_path / "b", stop=date(2021, 3, 31))
    assert snapshot(a, pa) == snapshot(b, pb)
    assert a.ledger.rebuild(pa).to_dict() == st.to_dict()


def test_act_rebalance_trims_overweight_and_never_levers(tmp_path: Path) -> None:
    w = world(tmp_path, ("A", "B"))
    d = [date(2021, 1, 4), date(2021, 1, 5), date(2021, 1, 6), date(2021, 1, 7)]
    bars(w, "A", dict(zip(d, ["10", "20", "20", "20"], strict=True)))
    bars(w, "B", dict(zip(d, ["10", "10", "10", "10"], strict=True)))
    bars(w, "X", dict(zip(d, ["100", "100", "60", "60"], strict=True)))  # benchmark -40 % on d[2]
    spec = {"kind": "target_weights", "weights": {"A": "0.5", "B": "0.5"},
            "crisis": {"benchmark": "X", "benchmark_drawdown": DD, "act": "rebalance"}}  # fmt: skip
    cfg = SimConfig(("A", "B"), date(2021, 1, 1), D("2002"), strategy=spec)
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    (rec,) = records(w, "p")
    assert (rec.day, rec.outcome, rec.payload["action"]) == (d[2], "act", "rebalance")
    assert rec.payload["metrics"]["benchmark_drawdown"]["value"] == "0.4"
    sells = [e for e in w.ledger.events("p") if isinstance(e, Sell)]
    # d[2]: A 100 sh * 20 = 2000, B 1000, total 3000, target 1500 each: sell 500 / 20 = 25 sh.
    assert [(e.event_time.date(), e.instrument_id, e.quantity) for e in sells] == [
        (d[2], "A", D("25.000000"))
    ]
    # d[3] (act persists): cash 499 (500 - fee 1) buys B up to its deficit; no sale, no debt.
    buys = [e for e in w.ledger.events("p") if isinstance(e, Buy) and e.event_time.date() == d[3]]
    assert [e.instrument_id for e in buys] == ["B"]
    st = w.ledger.state("p")
    assert st.cash["EUR"] >= 0 and all(q > 0 for q in st.positions().values())


def test_rules_use_no_future_data(tmp_path: Path) -> None:
    days = [date(2021, 1, 4 + i) for i in range(6)]
    full = ["100", "100", "90", "60", "100", "100"]
    spec = {"kind": "target_weights", "weights": {"S": "1"},
            "crisis": {"benchmark": "X", "benchmark_drawdown": DD}}  # fmt: skip

    def go(t: Path, bench: list[str]) -> list[tuple[date, str]]:
        w = world(t)
        bars(w, "S", dict(zip(days, ["10"] * 6, strict=True)))
        bars(w, "X", dict(zip(days, bench, strict=True)))
        w.sim.create("p", "t", SimConfig(("S",), D1, D("1001"), strategy=spec), NOW)
        w.sim.advance("p", days[3])  # nothing after the 7th exists for the run
        return [(r.day, r.outcome) for r in records(w, "p")]

    # Bars after the evaluated day (a crash that never happens, or a recovery) change nothing.
    a = go(tmp_path / "a", full)
    b = go(tmp_path / "b", full[:4] + ["1", "1"])
    c = go(tmp_path / "c", full[:4] + ["1000", "1000"])
    assert a == b == c == [(days[2], "observe"), (days[3], "act")]  # 0.1 then 0.4 -> act


def test_missing_data_is_a_visible_status_not_a_guess(tmp_path: Path) -> None:
    w = world(tmp_path)
    days = [date(2021, 1, 4 + i) for i in range(4)]
    bars(w, "S", dict(zip(days, ["10"] * 4, strict=True)))  # benchmark X has no bars at all
    spec = {"kind": "target_weights", "weights": {"S": "1"},
            "crisis": {"benchmark": "X", "benchmark_drawdown": DD}}  # fmt: skip
    w.sim.create("p", "t", SimConfig(("S",), D1, D("1001"), strategy=spec), NOW)
    w.sim.advance("p", days[1])
    w.sim.advance("p")  # a later call does not repeat the status
    (rec,) = records(w, "p")
    assert (rec.outcome, rec.reason_key) == ("skipped", "crisis_data_missing")
    assert rec.payload["unavailable"] == ["benchmark_drawdown"] and rec.payload["level"] == "none"


def test_new_version_switches_rules_on_and_off(tmp_path: Path) -> None:
    w, pid = run(tmp_path, PATH[:3], crisis(), to=D3)  # observe at D3
    assert [r.outcome for r in records(w, pid)] == ["observe"]
    guards = list_versions(w.engine, pid)[-1].guardrails
    add_version(w.engine, pid, D4, "rules off", TARGET, guards, NOW)
    bars(w, "S", {D4: "9.6", D5: "8.4"})
    w.sim.advance(pid)
    last = records(w, pid)[-1]
    assert (last.day, last.outcome, last.reason_key, last.config_version) == (
        D4, "resolved", "crisis_disabled", 2)  # fmt: skip
    assert [r.outcome for r in records(w, pid)] == ["observe", "resolved"]  # no more records


# -- units ----------------------------------------------------------------------------


def test_volatility_hand_computed() -> None:
    # closes 100, 120, 120, 96: returns +0.2, 0, -0.2; mean 0; sample variance 0.08 / 2 = 0.04;
    # sd 0.2; with 256 days annualised: 0.2 * sqrt(256) = 3.2.
    closes = [D("100"), D("120"), D("120"), D("96")]
    assert realised_volatility(closes, 3, 256) == D("3.2")
    assert realised_volatility(closes, 4, 256) is None  # too short: unavailable, not guessed
    rules = CrisisRules.parse({"crisis": {
        "benchmark": "X", "volatility_window_days": 3, "annualisation_days": 256,
        "benchmark_volatility": {"observe": "3.2", "review": "3.5", "act": "4"}}})  # fmt: skip
    assert rules is not None
    hist = [(date(2021, 1, 4 + i), c) for i, c in enumerate(closes)]
    ev = evaluate(rules, date(2021, 1, 7), None, hist)
    assert ev.level is Level.OBSERVE and ev.metrics["benchmark_volatility"]["value"] == D("3.2")
    assert evaluate(rules, date(2021, 1, 7), None, hist[:3]).metrics == {}  # too short
    assert evaluate(rules, date(2021, 3, 1), None, hist).metrics == {}  # stale bars


def test_drawdown_and_index_ignore_cashflows() -> None:
    assert drawdown_of([D("10"), D("12"), D("9")]) == D("0.25")
    idx = PortfolioIndex()
    idx.commit(D("1000"), D("1000"))  # day 1: deposit 1000
    idx.commit(D("1100"), D("0"))  # +10 %
    # day 3: deposit 900 on top of a flat market: 2000 - 900 = 1100 -> index unchanged
    assert idx.drawdown(D("2000"), D("900")) == 0
    idx.commit(D("2000"), D("900"))
    assert idx.index == D("1.1")
    # day 4: -5 % market, then a 500 withdrawal: 1400 + 500 = 1900 = 0.95 * 2000;
    # index 1.1 * 0.95 = 1.045, peak 1.1: drawdown 1 - 0.95 = 0.05
    assert idx.drawdown(D("1400"), D("-500")) == D("0.05")
    assert PortfolioIndex.rebuild(
        [(date(2021, 1, 4), D("1000")), (date(2021, 1, 5), D("1100"))],
        {date(2021, 1, 4): D("1000")},
    ).index == D("1.1")


@pytest.mark.parametrize(
    ("crisis_spec", "msg"),
    [
        ({}, "at least one"),
        ({"portfolio_drawdown": {"observe": "0.2", "review": "0.1"}}, "increasing"),
        ({"portfolio_drawdown": {"observe": "1.5"}}, "at most 1"),
        ({"portfolio_drawdown": {"warn": "0.1"}}, "needs thresholds"),
        ({"benchmark_drawdown": DD}, "benchmark instrument"),
        ({"portfolio_drawdown": DD, "act": "sell_all"}, "must be one of"),
        ({"portfolio_drawdown": DD, "leverage": 2}, "unknown crisis parameter"),
        ({"portfolio_drawdown": DD, "volatility_window_days": 1}, ">= 2"),
    ],
)
def test_invalid_rules_are_rejected(crisis_spec: dict[str, Any], msg: str) -> None:
    with pytest.raises(ValueError, match=msg):
        make_strategy({**TARGET, "crisis": crisis_spec})


def test_rebalance_needs_target_weights() -> None:
    spec = {"version": 1, "kind": "hybrid", "core": "E", "universe": ["A", "B"], "holdings": 1,
            "crisis": {"portfolio_drawdown": DD, "act": "rebalance"}}  # fmt: skip
    with pytest.raises(ValueError, match="not modelled"):
        make_strategy(spec)


def test_rest_crisis_endpoint_and_version_validation(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    InstrumentMaster(app.state.engine).upsert(MasterInstrument("E", "E", "EUR", DataType.ETF))
    client = TestClient(app)
    body = {
        "name": "T",
        "config": {
            "instruments": ["E"],
            "start_date": "2020-01-01",
            "start_capital": "1000",
            "strategy_yaml": "version: 1\nkind: passive\ninstrument: E\ncrisis:\n"
            "  portfolio_drawdown: {observe: 0.1, review: 0.2, act: 0.3}\n",
        },
    }
    r = client.post("/api/portfolios", json=body)
    assert r.status_code == 201, r.text
    pid = r.json()["portfolio_id"]
    out = client.get(f"/api/portfolios/{pid}/crisis").json()
    assert out == {"enabled": True, "level": "none", "history": []}
    bad = client.post(
        f"/api/portfolios/{pid}/strategy-versions",
        json={
            "reason": "x",
            "strategy": {
                "kind": "passive",
                "instrument": "E",
                "crisis": {"portfolio_drawdown": {"observe": "0"}},
            },
        },
    )
    assert bad.status_code == 422 and "sim.invalid_config" in bad.text
    assert client.get("/api/portfolios/nope/crisis").status_code == 404
