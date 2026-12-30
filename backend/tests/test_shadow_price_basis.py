"""#422: an alternative values every day with the closes the depot's run of that day had.

Synthetic depot: 100 fund units (and 10 stock units at 20.00 where a second position is needed to
simulate the day). The fund closes at 30.00; its 35.00 of 4 March reaches the cache only after
the depot simulated that day, so the depot carries 30.00: 3000.00 + 200.00 = 3200.00.
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import shadows
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.sim import basis as price_basis
from foliosimlab.sim.engine import Simulator
from test_opening import START, App, position
from test_shadow_identical_cashflows import (
    FUND_ISIN,
    STOCK_ISIN,
    WORLD,
    alternatives,
    assert_keep_equals_depot,
    compare,
)

DAYS = [date(2021, 3, d) for d in (2, 3, 4, 5, 8)]
LATE = DAYS[2]


@pytest.fixture
def app(tmp_path: Path) -> App:
    a = App(tmp_path)
    a.instrument("FND", FUND_ISIN, DataType.ETF)
    a.instrument("STK", STOCK_ISIN)
    a.instrument(WORLD, WORLD, DataType.ETF)
    return a


def feed(app: App, days: list[date], fund_missing: tuple[date, ...] = (LATE,)) -> None:
    days = [START, *days]
    app.bars("FND", {d: "30" for d in days if d not in fund_missing})
    app.bars("STK", {d: "20" for d in days})
    app.bars(WORLD, {d: "50" for d in days})


def depot(app: App, stock: bool = True) -> str:
    held = [position(FUND_ISIN, "100", "10", acquired="2019-01-01")]
    if stock:
        held.append(position(STOCK_ISIN, "10", "10", acquired="2019-01-01"))
    pid = app.create(opening_positions=held, broker_profile="neobroker")
    app.run(pid)
    return pid


def simulator(app: App) -> Simulator:
    return Simulator(app.ledger, app.store, app.app.state.engine)


def values(app: App, pid: str) -> dict[str, str]:
    return {v["day"]: v["value"] for v in app.get(f"{pid}/performance")["valuations"]}


@pytest.mark.parametrize("stock", [True, False], ids=["carried close", "day never simulated"])
def test_a_close_that_arrived_late_stays_out_of_the_alternatives(app: App, stock: bool) -> None:
    feed(app, DAYS)
    pid = depot(app, stock)
    app.bars("FND", {LATE: "35"})
    ids = alternatives(app, pid, "keep", "switch")
    if stock:
        assert values(app, pid)[LATE.isoformat()] == "3200.00"
    else:  # no other bar ticked the depot's clock
        assert LATE.isoformat() not in values(app, pid)
    assert_keep_equals_depot(app, pid, ids["keep"])
    switch = compare(app, pid)["by_kind"]["switch"]
    assert switch["series"][0]["day"] == START.isoformat()
    if stock:  # it sells on the first day at the depot's prices
        assert switch["value"] is not None

    sim = simulator(app)
    assert shadows.sync_cashflows(sim, pid) == []  # nothing to repair
    for sid in ids.values():  # also from scratch
        before = values(app, sid)
        admin.reset_run(sim.db, sid)
        sim.advance(sid)
        assert values(app, sid) == before
    assert_keep_equals_depot(app, pid, ids["keep"])


def test_an_alternative_simulated_by_an_earlier_version_is_simulated_again(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    feed(app, DAYS)
    pid = depot(app)
    app.bars("FND", {LATE: "35"})
    with monkeypatch.context() as m:
        m.setattr(price_basis, "follow", lambda *a, **k: None)
        ids = alternatives(app, pid, "keep")
    assert values(app, ids["keep"])[LATE.isoformat()] == "3700.00"  # the close of the day
    sim = simulator(app)
    assert shadows.sync_cashflows(sim, pid, advance=True) == [ids["keep"]]
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert shadows.sync_cashflows(sim, pid, advance=True) == []


def test_a_corrected_close_and_later_days(app: App) -> None:
    feed(app, DAYS[:3], fund_missing=())
    pid = depot(app)
    app.bars("FND", {DAYS[1]: "31"})  # correction of a simulated day
    ids = alternatives(app, pid, "keep")
    assert values(app, ids["keep"])[DAYS[1].isoformat()] == "3200.00"
    assert_keep_equals_depot(app, pid, ids["keep"])

    feed(app, DAYS[3:], fund_missing=())
    app.run(pid)
    app.run(ids["keep"])
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert shadows.sync_cashflows(simulator(app), pid) == []


def test_a_close_delivered_between_two_runs_without_a_new_day(app: App) -> None:
    feed(app, DAYS)
    pid = depot(app)
    ids = alternatives(app, pid, "keep")
    app.bars("FND", {LATE: "35"})
    for _ in range(2):  # the same-day retry
        app.run(pid)
        app.run(ids["keep"])
        assert_keep_equals_depot(app, pid, ids["keep"])
    assert shadows.sync_cashflows(simulator(app), pid) == []


def test_an_alternative_ahead_of_the_depot_is_simulated_again(app: App) -> None:
    feed(app, DAYS[:2], fund_missing=())
    pid = depot(app)
    ids = alternatives(app, pid, "keep")
    feed(app, DAYS[2:], fund_missing=(LATE,))
    app.run(ids["keep"])  # before the depot
    app.bars("FND", {LATE: "35"})
    app.run(pid)  # sees the close
    sim = simulator(app)
    assert shadows.sync_cashflows(sim, pid, advance=True) == [ids["keep"]]
    assert values(app, ids["keep"])[LATE.isoformat()] == "3700.00"
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert shadows.sync_cashflows(sim, pid, advance=True) == []


def test_the_report_keeps_the_stored_days(app: App) -> None:
    """Figures read next to the stored values (net value after tax) find the same closes."""
    feed(app, DAYS)
    pid = depot(app)
    app.bars("FND", {LATE: "35"})
    ids = alternatives(app, pid, "keep")
    out: dict[str, Any] = compare(app, pid)
    row = out["by_kind"]["keep"]
    day = next(i for i, v in enumerate(row["series"]) if v["day"] == LATE.isoformat())
    assert row["series"][day] == out["depot"]["series"][day]
    assert D(row["series"][day]["net_liquidation_value"]) < D("3200.00")
    for url in ("holdings", "performance"):
        assert app.get(f"{ids['keep']}/{url}") is not None
