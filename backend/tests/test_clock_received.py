"""Only shares the portfolio holds extend its simulation calendar (#218).

``sim_world``: 1000 EUR on 2024-01-01, all into S at 10.00; S and C trade on 01-04, 02-05 and
03-04. ``EXTRA`` is a day on which only C trades. All fixtures are synthetic.
"""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.ports import CorporateAction, CorporateActionKind
from foliosimlab.sim.config import SimConfig
from test_corporate_actions import act, sim_world
from test_received_shares import EX, MERGER, merger, spin_off
from test_sim import NOW, bars

SPLIT = CorporateActionKind.SPLIT
DELISTING = CorporateActionKind.DELISTING
EXTRA = date(2024, 2, 7)
BASE_DAYS = ["2024-01-04", "2024-02-05", "2024-03-04"]
HAND_OUTS = [spin_off(), merger()]
IDS = ["spin_off", "stock_merger"]


def days(w: Any, pid: str = "p") -> list[str]:
    with w.engine.connect() as c:
        rows = c.execute(
            text("SELECT day FROM valuation_snapshot WHERE portfolio_id=:p ORDER BY day"),
            {"p": pid},
        ).all()
    return [r.day for r in rows]


def outcome(w: Any, pid: str = "p") -> tuple[list[Any], list[tuple[Any, ...]]]:
    """Ledger events (without ids and record times) and valuations."""
    events = [
        {k: v for k, v in vars_of(e).items() if k not in ("event_id", "recorded_at")}
        for e in w.ledger.events(pid)
    ]
    with w.engine.connect() as c:
        rows = c.execute(
            text("SELECT * FROM valuation_snapshot WHERE portfolio_id=:p ORDER BY day"),
            {"p": pid},
        ).all()
    return events, [tuple(r) for r in rows]


def vars_of(e: Any) -> dict[str, Any]:
    from dataclasses import asdict

    return {"type": type(e).__name__, **asdict(e)}


@pytest.mark.parametrize("action", HAND_OUTS, ids=IDS)
def test_ex_date_before_start_adds_no_days(
    tmp_path: Path, action: tuple[date, CorporateAction]
) -> None:
    w = sim_world(tmp_path, [])
    early = CorporateAction(
        "S", date(2023, 12, 1), action[1].kind, action[1].value, "t", "early", "C",
        action[1].cost_share, None, action[1].fraction_price,
    )  # fmt: skip
    w.store.write_actions([early], NOW)
    bars(w, "C", {EXTRA: "4.00"})
    w.sim.advance("p")
    assert days(w) == BASE_DAYS


@pytest.mark.parametrize("action", HAND_OUTS, ids=IDS)
def test_parent_not_held_adds_no_days(tmp_path: Path, action: tuple[date, CorporateAction]) -> None:
    w = sim_world(tmp_path, [action])
    w.ledger.add_instrument(Instrument("T", InstrumentType.STOCK, "EUR"))
    bars(w, "T", {date.fromisoformat(d): "5.00" for d in BASE_DAYS})
    weights = {"kind": "target_weights", "weights": {"T": "1"}}  # S is configured, never bought
    w.sim.create(
        "q", "t", SimConfig(("S", "T"), date(2024, 1, 1), D("1000"), strategy=weights), NOW
    )
    bars(w, "C", {EXTRA: "4.00"})
    assert EXTRA not in w.sim.pending_days("q")
    w.sim.advance("q")
    assert days(w, "q") == BASE_DAYS


@pytest.mark.parametrize(
    "child", ["unknown", "foreign"], ids=["unknown_child", "foreign_currency_child"]
)
def test_rejected_stock_merger_adds_no_days(tmp_path: Path, child: str) -> None:
    w = sim_world(tmp_path, [])
    if child == "foreign":
        w.ledger.add_instrument(Instrument(child, InstrumentType.STOCK, "USD"))
    w.store.write_actions([CorporateAction("S", EX, MERGER, D("1"), "t", "m", child)], NOW)
    bars(w, child, {EXTRA: "4.00"})
    w.sim.advance("p")
    assert days(w) == BASE_DAYS


def test_parent_gone_before_the_hand_out_adds_no_days(tmp_path: Path) -> None:
    # delisting and spin-off fall on the same clock day; the delisting of 02-01 comes first
    gone = act(DELISTING, date(2024, 2, 1), "1")
    w = sim_world(tmp_path, [gone, spin_off()])
    bars(w, "C", {EXTRA: "4.00"})
    w.sim.advance("p", date(2024, 2, 5))
    w.sim.advance("p")
    assert w.ledger.state("p").position("C") == 0
    assert str(EXTRA) not in days(w)


@pytest.mark.parametrize("action", HAND_OUTS, ids=IDS)
def test_held_received_share_extends_the_calendar(
    tmp_path: Path, action: tuple[date, CorporateAction]
) -> None:
    w = sim_world(tmp_path, [action])
    bars(w, "C", {date(2024, 1, 15): "4.00", EXTRA: "4.00"})
    w.sim.advance("p")
    assert days(w) == ["2024-01-04", "2024-02-05", "2024-02-07", "2024-03-04"]


def test_hand_out_on_a_day_only_the_child_trades(tmp_path: Path) -> None:
    # S has no bar from the ex-date on: the child's first day applies the merger, same run
    ex = date(2024, 3, 6)
    w = sim_world(tmp_path, [act(MERGER, ex, "10", child_instrument_id="C")])
    bars(w, "C", {date(2024, 3, 8): "4.00", date(2024, 4, 4): "4.00"})
    w.sim.advance("p")
    assert days(w) == [*BASE_DAYS, "2024-03-08", "2024-04-04"]
    assert w.ledger.state("p").positions() == {"C": D("999")}


def test_split_before_the_merger_counts_for_fractions(tmp_path: Path) -> None:
    # 99.9 S split 10:1 -> 999 whole C at ratio 1: accepted without a fraction price
    ex = date(2024, 3, 6)
    w = sim_world(tmp_path, [act(SPLIT, ex, "10"), act(MERGER, ex, "1", child_instrument_id="C")])
    bars(w, "C", {date(2024, 3, 8): "4.00"})
    w.sim.advance("p")
    assert days(w) == [*BASE_DAYS, "2024-03-08"]
    assert w.ledger.state("p").positions() == {"C": D("999")}


def test_days_stop_when_the_received_share_is_gone(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [spin_off()])
    w.store.write_actions(
        [CorporateAction("C", date(2024, 2, 7), DELISTING, D("4"), "t", "d")], NOW
    )
    bars(w, "C", {EXTRA: "4.00", date(2024, 2, 9): "4.00"})
    w.sim.advance("p")
    assert days(w) == ["2024-01-04", "2024-02-05", "2024-02-07", "2024-03-04"]


@pytest.mark.parametrize("action", HAND_OUTS, ids=IDS)
def test_one_run_equals_step_by_step(tmp_path: Path, action: tuple[date, CorporateAction]) -> None:
    worlds = []
    for name in ("one", "steps"):
        (tmp_path / name).mkdir()
        w = sim_world(tmp_path / name, [action])
        bars(w, "C", {date(2024, 1, 15): "4.00", EXTRA: "4.00", date(2024, 4, 4): "4.00"})
        worlds.append(w)
    one, steps = worlds
    one.sim.advance("p")
    day = date(2024, 1, 1)
    while day <= date(2024, 4, 4):
        steps.sim.advance("p", day)
        day += timedelta(days=1)
    assert days(one) == days(steps)
    assert outcome(one) == outcome(steps)


def test_progress_total_ends_at_the_days_walked(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [act(MERGER, date(2024, 3, 6), "10", child_instrument_id="C")])
    bars(w, "C", {date(2024, 3, 8): "4.00", date(2024, 4, 4): "4.00"})
    seen: list[tuple[int, int]] = []
    result = w.sim.advance("p", progress=lambda done, total: seen.append((done, total)))
    assert [d for d, _ in seen] == list(range(1, result.days + 1))
    assert all(done <= total for done, total in seen)
    assert seen[-1] == (result.days, result.days)


def test_stale_holding_on_a_received_share_day_stays_price_missing(tmp_path: Path) -> None:
    # 02-12 is 7 calendar days after the last S bar (limit 5): no valid S price exists
    w = sim_world(tmp_path, [spin_off()])
    bars(w, "C", {date(2024, 2, 9): "4.00", date(2024, 2, 12): "4.00"})
    w.sim.advance("p")
    body = TestClient(create_app(tmp_path)).get("/api/portfolios/p/performance").json()
    flags = {v["day"]: v["flags"] for v in body["valuations"]}
    assert flags["2024-02-09"] == ["performance.price_stale"]  # 4 days old: still used
    assert flags["2024-02-12"] == ["performance.price_missing"]
