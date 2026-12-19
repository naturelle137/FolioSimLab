"""Counterfactual engine tests; expected values are hand-computed in the comments."""

import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app import cli
from foliosimlab.app.ledger_service import encode_event
from foliosimlab.app.server import create_app
from foliosimlab.core.events import DividendPaid
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.counterfactual import (
    Alternative,
    CounterfactualError,
    alternative_from_dict,
    fork,
    run_counterfactual,
)
from foliosimlab.strategy.base import Proposal, Side
from foliosimlab.strategy.factory import make_strategy as real_make_strategy
from test_sim import NOW, Scripted, World, bars, three_years, world

D1, D2, D3 = date(2021, 3, 1), date(2021, 4, 1), date(2021, 5, 3)


def trade_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """Buy 2000 on D1, sell 100 shares on D2 (price 25). Only ``scripted`` specs are scripted."""
    w = world(tmp_path)
    bars(w, "S", {D1: "10.00", D2: "25.00", D3: "25.00"})
    script = {
        D1: [Proposal("S", Side.BUY, amount=D("2000"))],
        D2: [Proposal("S", Side.SELL, quantity=D("100"))],
    }
    monkeypatch.setattr(
        "foliosimlab.sim.engine.make_strategy",
        lambda spec: Scripted(script) if spec["kind"] == "scripted" else real_make_strategy(spec),
    )
    cfg = SimConfig(("S",), D1, D("10000"), strategy={"kind": "scripted"})
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    return w


def dump(w: World, pid: str = "p") -> dict[str, Any]:
    with w.engine.connect() as c:
        snaps = c.execute(text("SELECT * FROM valuation_snapshot ORDER BY day")).all()
        versions = c.execute(text("SELECT * FROM strategy_config_version")).all()
    ev = [(type(e).__name__, e.event_time, e.sequence, encode_event(e), e.decision_id)
          for e in w.ledger.events(pid)]  # fmt: skip
    return {
        "events": ev, "decisions": list_decisions(w.engine, pid), "snaps": snaps,
        "versions": versions, "state": w.ledger.state(pid).to_dict(),
        "last_day": w.sim.last_day(pid),
    }  # fmt: skip


def test_do_nothing_vs_scripted_sell_matches_hand_computed_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = trade_world(tmp_path, monkeypatch)
    before = dump(w)
    r = run_counterfactual(w.engine, w.store, "p", Alternative("hold"), D2)
    # Actual: buy fee 1.00, 1999/10 = 199.9 sh, cost 2000.00. Sell 100 @ 25: lot cost 1000.50,
    # proceeds 2500 - 1.00 sell fee = 2499, gain 1498.50 - 801 allowance = 697.50: KapESt
    # 174.38 (174.375), Soli 9.59 (9.5909). Cash 10000 - 1999 - 1 + 2500 - 1 - 183.97 = 10315.03,
    # 99.9 sh @ 25 = 2497.50.
    # Final value 12812.53, taxes 183.97, fees 2.00.
    # Do nothing: cash 8000.00, 199.9 sh @ 25 = 4997.50, final 12997.50, no tax, fee 1.00.
    assert r["actual"]["final_value"] == "12812.53"
    assert r["counterfactual"]["final_value"] == "12997.50"
    assert (r["actual"]["metrics"]["taxes"], r["actual"]["metrics"]["fees"]) == ("183.97", "2.00")
    assert (r["counterfactual"]["metrics"]["taxes"], r["counterfactual"]["metrics"]["fees"]) == (
        "0", "1.00")  # fmt: skip
    # Delta 184.97 = 183.97 tax + 1.00 fee saved.
    assert r["deltas"]["final_value"] == "184.97"
    assert (r["deltas"]["taxes"], r["deltas"]["fees"]) == ("-183.97", "-1.00")
    # TWR: day 1 value 9999.00 (8000 cash + 199.9 * 10); day 2 and 3 are flat at the new value.
    # actual 12812.53/9999 - 1 = 0.28138..., do nothing 12997.50/9999 - 1 = 0.29987...
    assert D(r["actual"]["metrics"]["twr"]) == (D("12812.53") / D("9999") - 1).quantize(
        D(r["actual"]["metrics"]["twr"])
    )
    assert D(r["counterfactual"]["metrics"]["twr"]) == (D("12997.50") / D("9999") - 1).quantize(
        D(r["counterfactual"]["metrics"]["twr"])
    )
    assert D(r["deltas"]["twr"]) > 0
    assert r["deltas"]["max_drawdown"] is not None
    assert r["diverging_decisions"] == [
        {"day": "2021-04-01", "path": "actual", "decision_id": "p:2021-04-01:1",
         "kind": "proposal", "instrument_id": "S", "side": "sell", "outcome": "executed",
         "reason": None, "quantity": "100", "value": "2500.00"},
    ]  # fmt: skip
    assert dump(w) == before  # the real portfolio is untouched


def test_replay_reproduces_the_original_ledger_exactly(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    w.sim.advance(pid)
    before = dump(w)
    # Forks before the split, on a dividend day, on a savings day and on the first day.
    for day in (date(2021, 1, 4), date(2021, 6, 4), date(2022, 3, 4), date(2023, 6, 4),
                date(2023, 12, 4)):  # fmt: skip
        b = fork(w.engine, w.store, pid, day, Alternative("replay"))
        b.sim.advance(pid, b.end)
        assert b.ledger.events(pid) == w.ledger.events(pid)
        assert list_decisions(b.engine, pid) == list_decisions(w.engine, pid)
        assert b.ledger.state(pid).to_dict() == w.ledger.state(pid).to_dict()
        with b.engine.connect() as c:
            snaps = c.execute(text("SELECT * FROM valuation_snapshot ORDER BY day")).all()
        assert snaps == before["snaps"]
        b.engine.dispose()
    r = run_counterfactual(w.engine, w.store, pid, Alternative("replay"), date(2022, 3, 4))
    assert r["actual"] == r["counterfactual"]
    assert r["diverging_decisions"] == []
    assert all(v is None or D(v) == 0 for v in r["deltas"].values())
    assert dump(w) == before


def test_fork_before_the_fork_date_shares_history(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    w.sim.advance(pid)
    b = fork(w.engine, w.store, pid, date(2022, 3, 4), Alternative("hold"))
    kept = b.ledger.events(pid)
    assert kept == [e for e in w.ledger.events(pid) if e.event_time.date() < date(2022, 3, 4)]
    assert b.sim.last_day(pid) == date(2022, 2, 4)
    assert list_decisions(b.engine, pid) == [
        d for d in list_decisions(w.engine, pid) if d.day < date(2022, 3, 4)
    ]
    b.engine.dispose()


def test_hold_keeps_savings_and_dividends(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    w.sim.advance(pid)
    b = fork(w.engine, w.store, pid, date(2022, 1, 4), Alternative("hold"))
    b.sim.advance(pid, b.end)
    deposits = [e for e in b.ledger.events(pid) if type(e).__name__ == "Deposit"]
    assert len(deposits) == 37  # start capital + 36 instalments, as in the original
    # Nothing is bought from 2022-01-04: 227.295 sh (see test_sim) -> 454.59 after the 2:1 split.
    # 2023-06-04 dividend 454.59 * 2.00 = 909.18, inside the fresh 2023 allowance: no tax.
    # Reinvested: fee 1.00, 908.18 / 5.00 = 181.636 sh -> 636.226. Cash: 24 instalments = 2400.
    div = [e for e in b.ledger.events(pid) if isinstance(e, DividendPaid)]
    assert div[-1].gross.amount == D("909.18")
    assert b.ledger.state(pid).positions() == {"S": D("636.226")}
    assert b.ledger.state(pid).cash == {"EUR": D("2400.00")}
    b.engine.dispose()


def test_other_strategy_and_version_alternatives(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    w.sim.advance(pid)
    r = run_counterfactual(
        w.engine, w.store, pid,
        Alternative("strategy", strategy={"kind": "hold"}), date(2023, 1, 4),
    )  # fmt: skip
    assert r["alternative"]["kind"] == "strategy"
    assert D(r["deltas"]["final_value"]) < 0  # 12 months of savings left uninvested at 5.00 prices
    fork_day = date(2023, 1, 4)
    for alt, msg in (
        (Alternative("strategy", strategy={"kind": "nope"}), "invalid_strategy"),
        (Alternative("version", version=9), "version_unknown"),
    ):
        with pytest.raises(CounterfactualError, match=msg):
            run_counterfactual(w.engine, w.store, pid, alt, fork_day)
    dividend = next(d for d in list_decisions(w.engine, pid) if d.kind == "dividend")
    with pytest.raises(CounterfactualError, match="decision_not_an_executed_order"):
        run_counterfactual(w.engine, w.store, pid, Alternative("skip", decision_id=dividend.id))
    # A recorded second version (hold from 2023-01-04); version 1 is the alternative to it.
    from foliosimlab.sim.versions import add_version, guardrails_of

    add_version(w.engine, pid, date(2023, 1, 4), "pause", {"kind": "hold"},
                guardrails_of(w.sim.config(pid)))  # fmt: skip
    cf = run_counterfactual(w.engine, w.store, pid, Alternative("version", version=1),
                            date(2023, 1, 4))  # fmt: skip
    assert cf["alternative"] == {"kind": "version", "version": 1}


def test_skip_one_recorded_decision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = trade_world(tmp_path, monkeypatch)
    before = dump(w)
    sell = "p:2021-04-01:1"
    r = run_counterfactual(w.engine, w.store, "p", Alternative("skip", decision_id=sell))
    assert r["fork_date"] == "2021-04-01"  # default: the skipped decision's day
    assert r["counterfactual"]["final_value"] == "12997.50"  # same as do nothing here
    assert r["deltas"]["taxes"] == "-183.97"
    b = fork(w.engine, w.store, "p", date(2021, 4, 1), Alternative("skip", decision_id=sell))
    b.sim.advance("p", b.end)
    rejected = [d for d in list_decisions(b.engine, "p") if d.outcome == "rejected"]
    assert [(d.id, d.reason_key) for d in rejected] == [(sell, "counterfactual_skipped")]
    b.engine.dispose()
    with pytest.raises(CounterfactualError, match="decision_unknown"):
        run_counterfactual(w.engine, w.store, "p", Alternative("skip", decision_id="nope"))
    assert dump(w) == before


def test_invalid_requests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = trade_world(tmp_path, monkeypatch)
    for day in (date(2020, 1, 1), date(2022, 1, 1)):
        with pytest.raises(CounterfactualError, match="fork_outside_history"):
            run_counterfactual(w.engine, w.store, "p", Alternative("hold"), day)
    with pytest.raises(CounterfactualError, match="fork_date_required"):
        run_counterfactual(w.engine, w.store, "p", Alternative("hold"))
    with pytest.raises(CounterfactualError, match="missing_skip"):
        Alternative("skip")
    with pytest.raises(CounterfactualError, match="unknown_alternative"):
        alternative_from_dict({"kind": "x"})
    with pytest.raises(KeyError):
        run_counterfactual(w.engine, w.store, "zzz", Alternative("hold"), D2)


def api(tmp_path: Path) -> TestClient:
    w, _ = three_years(tmp_path)
    InstrumentMaster(w.engine).upsert(MasterInstrument("S", "Test S", "EUR", DataType.EQUITY))
    w.sim.advance("p")
    return TestClient(create_app(tmp_path))


def test_rest_endpoint(tmp_path: Path) -> None:
    client = api(tmp_path)
    ok = client.post("/api/portfolios/p/counterfactual",
                     json={"alternative": {"kind": "hold"}, "fork_date": "2023-01-04"})  # fmt: skip
    assert ok.status_code == 200
    body = ok.json()
    assert body["alternative"] == {"kind": "hold"} and body["fork_date"] == "2023-01-04"
    assert set(body["deltas"]) >= {"twr", "xirr", "max_drawdown", "taxes", "fees"}
    assert client.post("/api/portfolios/zzz/counterfactual",
                       json={"alternative": {"kind": "hold"}, "fork_date": "2023-01-04"}
                       ).status_code == 404  # fmt: skip
    bad = client.post("/api/portfolios/p/counterfactual", json={"alternative": {"kind": "hold"}})
    assert (bad.status_code, bad.json()["detail"]) == (422, "counterfactual.fork_date_required")


def test_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api(tmp_path)
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    argv = ["sim", "counterfactual", "--portfolio", "p", "--alternative", "hold",
            "--fork-date", "2023-01-04"]  # fmt: skip
    assert cli.main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["portfolio_id"] == "p" and out["alternative"] == {"kind": "hold"}
    assert cli.main(["sim", "counterfactual", "--portfolio", "p", "--alternative", "hold"]) == 1
    assert cli.main([*argv[:3], "zzz", *argv[4:]]) == 1  # unknown portfolio
