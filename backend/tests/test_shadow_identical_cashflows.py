"""Alternatives of a real depot under identical cashflows (#402); figures are hand-computed.

Depot: 100 units of an equity fund bought for 10.00, closing at 30.00 throughout (3000.00), a plan
of 100.00 per month on the 2nd from March to August 2021: six instalments. The broker executes each
at 31.00 (3.2 units = 99.20, fee 0.80), not at the close the simulation would use.
"""

from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.app import shadows
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.core.events import (
    Buy,
    Deposit,
    DividendPaid,
    Fee,
    LedgerEvent,
    PositionCorrection,
    TaxPaid,
)
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.core.ledger import LedgerError
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.engine import Simulator, _Day
from test_opening import START, App, position
from test_scheduler import Clock, FixtureProvider, _no_fx

FUND_ISIN, STOCK_ISIN = "DE000SYNTH01", "DE000SYNTH02"
WORLD = "IE00B4L5Y983"
DAYS = [START, *(date(2021, m, 2) for m in range(3, 9))]
PLAN = {"id": "1", "instrument_id": "FND", "amount": "100", "day": 2, "start": "2021-03"}


@pytest.fixture
def app(tmp_path: Path) -> App:
    a = App(tmp_path)
    a.instrument("FND", FUND_ISIN, DataType.ETF)
    a.instrument("STK", STOCK_ISIN)
    a.instrument(WORLD, WORLD, DataType.ETF)
    a.bars("FND", {d: "30" for d in DAYS})
    a.bars("STK", {d: "20" for d in DAYS})
    a.bars(WORLD, {d: "50" for d in DAYS})
    return a


def depot(app: App, positions: list[dict[str, Any]] | None = None, **config: Any) -> str:
    held = positions or [position(FUND_ISIN, "100", "10", acquired="2019-01-01")]
    auto = config.pop("auto_confirm", False)
    pid = app.create(opening_positions=held, broker_profile="neobroker", **config)
    if auto:
        r = app.client.patch(f"/api/portfolios/{pid}", json={"auto_confirm_savings": True})
        assert r.status_code == 200, r.text
    app.run(pid)
    return pid


def alternatives(app: App, pid: str, *kinds: str) -> dict[str, str]:
    body = {"alternatives": [{"kind": k} for k in kinds]}
    r = app.client.post(f"/api/portfolios/{pid}/alternatives", json=body)
    assert r.status_code == 201, r.text
    for s in r.json()["shadows"]:
        while (job := app.client.get(f"/api/jobs/{s['job']['job_id']}").json())[
            "state"
        ] == "running":
            pass
        assert job["state"] == "done", job
    return {s.kind: s.shadow_id for s in shadows.list_shadows(app.app.state.engine, pid)}


def compare(app: App, pid: str) -> dict[str, Any]:
    out: dict[str, Any] = app.get(f"{pid}/alternatives")
    out["by_kind"] = {a["kind"]: a for a in out["alternatives"]}
    return out


def assert_keep_equals_depot(app: App, pid: str, keep: str) -> None:
    out = compare(app, pid)
    row = out["by_kind"]["keep"]
    assert (row["value"], row["net_liquidation_value"]) == (
        out["depot"]["value"], out["depot"]["net_liquidation_value"],
    )  # fmt: skip
    assert (row["verdict"], row["difference"], row["basis"]) == ("equal", "0.00", "net")
    assert row["series"] == out["depot"]["series"]  # every day, not only the last
    assert app.ledger.state(keep).positions() == app.ledger.state(pid).positions()
    assert app.ledger.state(keep).cash == app.ledger.state(pid).cash


def expected(app: App, pid: str) -> list[str]:
    r = app.client.get(f"/api/portfolios/{pid}/savings-expectations", params={"status": "expected"})
    return [e["key"] for e in r.json()]


def confirm(app: App, pid: str, key: str) -> None:
    r = app.client.post(
        f"/api/portfolios/{pid}/savings-expectations/confirm",
        params={"key": key},
        json={"price": "31.00", "quantity": "3.2", "fee": "0.80"},
    )
    assert r.status_code == 201, r.text


def book(app: App, pid: str, **body: Any) -> dict[str, Any]:
    r = app.client.post(f"/api/portfolios/{pid}/real-bookings", json=body)
    assert r.status_code == 201, r.text
    return dict(r.json())


def deposits(app: App, pid: str) -> D:
    return sum((e.amount.amount for e in app.ledger.events(pid) if isinstance(e, Deposit)), D(0))


def test_hold_shadow_equals_the_depot_with_open_and_confirmed_executions(app: App) -> None:
    pid = depot(app, savings_plans=[PLAN])
    keys = expected(app, pid)
    assert len(keys) == 6
    for key in keys[:4]:
        confirm(app, pid, key)
    ids = alternatives(app, pid, "keep", "switch")
    # 4 x 3.2 units at 30.00 on top of 3000.00; nothing for the two open instalments.
    assert compare(app, pid)["depot"]["value"] == "3384.00"
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert deposits(app, ids["keep"]) == deposits(app, ids["switch"]) == D("400.00")
    for key in keys[4:]:  # confirmed after the shadows simulated those days
        confirm(app, pid, key)
    assert compare(app, pid)["depot"]["value"] == "3576.00"  # 119.2 units at 30.00
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert deposits(app, ids["keep"]) == deposits(app, ids["switch"]) == D("600.00")
    # The switch puts each confirmed execution into the world ETF, under its own plan fee.
    buys = [e for e in app.ledger.events(ids["switch"]) if isinstance(e, Buy)]
    assert [(b.instrument_id, b.event_time.date()) for b in buys[1:]] == [
        (WORLD, d) for d in DAYS[1:]
    ]
    assert [b.quantity * b.price for b in buys[1:]] == [D("100")] * 6  # no savings-plan fee

    # A cancelled execution leaves both sides again.
    buy = next(e for e in app.ledger.events(pid) if isinstance(e, Buy))
    r = app.client.post(f"/api/portfolios/{pid}/real-bookings/{buy.sequence}/reverse", json={})
    assert r.status_code == 201, r.text
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert deposits(app, ids["switch"]) == D("500.00")


def test_shadows_from_before_are_simulated_again(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run of the old rule paid the open instalments into the shadows: the next sync resets it."""
    pid = depot(app, savings_plans=[PLAN])
    with monkeypatch.context() as m:
        m.setattr(Simulator, "unfunded_instalments", lambda self, source: lambda key: False)
        ids = alternatives(app, pid, "keep")
    assert deposits(app, ids["keep"]) == D("600")
    sim = Simulator(app.ledger, app.store, app.app.state.engine)
    assert shadows.sync_cashflows(sim, pid, advance=True) == [ids["keep"]]
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert shadows.sync_cashflows(sim, pid, advance=True) == []  # stable


def test_hold_shadow_takes_dividends_taxes_and_fees_only_when_the_depot_does(app: App) -> None:
    held = [position(STOCK_ISIN, "100", "10", acquired="2019-01-01")]
    app.action("STK", date(2021, 5, 2), CorporateActionKind.DIVIDEND, "2.00")
    pid = depot(app, held, freistellungsauftrag_share="0")
    ids = alternatives(app, pid, "keep")
    assert_keep_equals_depot(app, pid, ids["keep"])  # expected: neither side has it
    assert not [e for e in app.ledger.events(ids["keep"]) if isinstance(e, DividendPaid)]
    book(app, pid, kind="dividend", day="2021-06-02", instrument_id="STK",
         gross="200.00", kapest="49.00", soli="2.69")  # fmt: skip
    book(app, pid, kind="fee", day="2021-07-02", amount="3.00")
    # 2000.00 + 200.00 - 49.00 - 2.69 - 3.00
    assert compare(app, pid)["depot"]["value"] == "2145.31"
    assert_keep_equals_depot(app, pid, ids["keep"])
    taxes = [e for e in app.ledger.events(ids["keep"]) if isinstance(e, TaxPaid)]
    assert [(t.kind, t.amount.amount) for t in taxes] == [
        ("kapest", D("49.00")), ("soli", D("2.69")),
    ]  # fmt: skip


ZERO_TAXES = [
    {"kapest": "0"},
    {"soli": "0"},
    {"kist": "0.00"},
    {"kapest": "0", "soli": "0", "kist": "0"},
]


@pytest.mark.parametrize("running", [False, True])
@pytest.mark.parametrize("taxes", ZERO_TAXES)
def test_a_dividend_tax_of_zero_replaces_the_estimate_in_the_hold_shadow(
    app: App, taxes: dict[str, str], running: bool
) -> None:
    """A typed 0 means the broker withheld nothing; a blank field keeps the estimate."""
    held = [position(STOCK_ISIN, "100", "10", acquired="2019-01-01")]
    app.action("STK", date(2021, 5, 2), CorporateActionKind.DIVIDEND, "2.00")
    pid = depot(app, held, freistellungsauftrag_share="0", church_tax_rate="0.09")
    ids = alternatives(app, pid, "keep") if running else {}
    book(app, pid, kind="dividend", day="2021-06-02", instrument_id="STK", gross="200.00", **taxes)
    ids = ids or alternatives(app, pid, "keep")
    app.run(ids["keep"])
    assert_keep_equals_depot(app, pid, ids["keep"])
    booked = [e for e in app.ledger.events(ids["keep"]) if isinstance(e, TaxPaid)]
    assert sorted((t.kind, t.amount.amount) for t in booked) == sorted(
        (e.kind, e.amount.amount)
        for e in app.ledger.events(pid)
        if isinstance(e, TaxPaid) and e.amount.amount
    )
    assert not {t.kind for t in booked} & taxes.keys()


@pytest.mark.parametrize("units", ["fewer", "more"])
def test_a_dividend_tax_of_zero_with_other_units_than_the_depot(app: App, units: str) -> None:
    held = [position(STOCK_ISIN, "100", "10", acquired="2019-01-01")]
    app.action("STK", date(2021, 5, 2), CorporateActionKind.DIVIDEND, "2.00")
    pid = depot(app, held, freistellungsauftrag_share="1")
    book(app, pid, kind="deposit", day="2021-03-02", amount="1000.00")
    ids = alternatives(app, pid, "keep")
    # An own trade before the ex-date is not copied: the depot holds 150 or 50, unchanged 100.
    side = "buy" if units == "fewer" else "sell"
    book(app, pid, kind=side, day="2021-04-02", instrument_id="STK", quantity="50", price="20")
    book(app, pid, kind="dividend", day="2021-06-02", instrument_id="STK", gross="150.00",
         kapest="0", soli="0", kist="0")  # fmt: skip
    app.run(ids["keep"])
    (paid,) = [e for e in app.ledger.events(ids["keep"]) if isinstance(e, DividendPaid)]
    assert paid.gross.amount == D("100.00" if units == "fewer" else "300.00")


def test_a_failed_hold_shadow_recovers_on_the_next_daily_run(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = [position(STOCK_ISIN, "100", "10", acquired="2019-01-01")]
    app.action("STK", date(2021, 5, 2), CorporateActionKind.DIVIDEND, "2.00")
    pid = depot(app, held, freistellungsauftrag_share="0")
    ids = alternatives(app, pid, "keep")

    def fail(self: _Day, *args: object) -> None:
        raise LedgerError("amount must be positive")

    with monkeypatch.context() as m:  # the run stops at the dividend, as it did before the fix
        m.setattr(_Day, "_take_dividend", fail)
        book(app, pid, kind="dividend", day="2021-06-02", instrument_id="STK", gross="200.00",
             kapest="0", soli="0")  # fmt: skip
        assert app.advance(ids["keep"])["state"] == "failed"
    Scheduler(
        app.app.state.engine, app.store.data_dir, lambda: (FixtureProvider([]), _no_fx()),
        app.app.state.update_progress, Clock(datetime(2021, 8, 2, 18, 5)),
    ).run("manual")  # fmt: skip
    assert_keep_equals_depot(app, pid, ids["keep"])


def test_the_hold_shadow_does_not_sell_and_keeps_the_dividend_of_all_its_units(app: App) -> None:
    held = [position(STOCK_ISIN, "100", "10", acquired="2019-01-01")]
    app.action("STK", date(2021, 5, 2), CorporateActionKind.DIVIDEND, "2.00")
    pid = depot(app, held, freistellungsauftrag_share="1")
    ids = alternatives(app, pid, "keep")
    book(app, pid, kind="sell", day="2021-04-02", instrument_id="STK", quantity="50", price="20")
    book(app, pid, kind="dividend", day="2021-06-02", instrument_id="STK", gross="100.00")
    assert app.ledger.state(ids["keep"]).positions() == {"STK": D("100")}
    # The depot got 2.00 on 50 units; unchanged it held 100 on the ex-date.
    (paid,) = [e for e in app.ledger.events(ids["keep"]) if isinstance(e, DividendPaid)]
    assert paid.gross.amount == D("200.00")
    assert compare(app, pid)["by_kind"]["keep"]["value"] == "2200.00"


def test_a_strategy_shadow_says_whether_it_decided(app: App) -> None:
    held = [
        position(FUND_ISIN, "100", "10", acquired="2019-01-01"),
        position(STOCK_ISIN, "10", "10", acquired="2019-01-01"),
    ]
    pid = depot(app, held)
    ids = alternatives(app, pid, "keep", "rebalance", "hybrid")
    rows = compare(app, pid)["by_kind"]
    assert rows["keep"]["decided"] is None  # no strategy of its own
    for kind in ("rebalance", "hybrid"):
        traded = any(isinstance(e, Buy) for e in app.ledger.events(ids[kind]))
        assert rows[kind]["decided"] is traded
    assert rows["rebalance"]["decided"] is False  # at its target weights


def report(app: App, **body: Any) -> dict[str, Any]:
    r = app.client.post("/api/comparison", json=body)
    assert r.status_code == 200, r.text
    return dict(r.json()["report"])


def test_the_report_lists_alternatives_and_the_world_etf_on_the_same_cashflows(app: App) -> None:
    pid = depot(app, savings_plans=[PLAN])
    assert app.client.get("/api/research/benchmarks").json() == []  # nothing runs yet
    for key in expected(app, pid)[:4]:
        confirm(app, pid, key)
    ids = alternatives(app, pid, "keep")
    listed = app.client.get("/api/research/benchmarks").json()
    assert "msci-world" in [b["id"] for b in listed]
    out = report(app, portfolio_ids=[pid])
    assert [a["id"] for a in out["agents"]] == [pid, ids["keep"]]
    assert out["conditions"]["identical"] is True and out["conditions"]["differences"] == []
    (bench,) = out["benchmarks"]
    assert (bench["id"], bench["status"]) == ("msci-world@1", "ok")
    depot_row, keep_row = out["agents"]
    assert "counterfactual" in depot_row and "counterfactual" not in keep_row
    assert depot_row["final_value"] == keep_row["final_value"] == "3384.00"
    # The depot's start value and the four executions it paid, not the two it still expects:
    # 3000.00 less the 1.00 order fee of its first purchase, + 4 x 100.00 at the free plan fee.
    assert bench["final_value"] == "3399.00"
    # A chosen alternative is not listed twice.
    again = report(app, portfolio_ids=[pid, ids["keep"]])
    assert [a["id"] for a in again["agents"]] == [pid, ids["keep"]]


def test_the_report_names_a_world_etf_without_prices(tmp_path: Path) -> None:
    a = App(tmp_path)
    a.instrument("FND", FUND_ISIN, DataType.ETF)
    a.bars("FND", {d: "30" for d in DAYS})
    pid = depot(a)
    alternatives(a, pid, "keep")
    (bench,) = report(a, portfolio_ids=[pid])["benchmarks"]
    assert (bench["id"], bench["status"], bench["final_value"]) == (
        "msci-world@1", "data_missing", None,
    )  # fmt: skip


def test_an_execution_of_a_plan_added_later_reaches_the_shadows(app: App) -> None:
    pid = depot(app, savings_plans=[PLAN], instruments=["FND"])
    ids = alternatives(app, pid, "keep", "switch")
    plan = {"instrument_id": "STK", "amount": "100", "day": 2, "start": "2021-03"}
    body = {"plans": [plan], "reason": "x"}
    r = app.client.post(f"/api/portfolios/{pid}/savings-plans", json=body)
    assert r.status_code == 201, r.text
    later = date(2021, 9, 2)
    for iid, close in (("FND", "30"), ("STK", "20"), (WORLD, "50")):
        app.bars(iid, {later: close})
    for p in (pid, *ids.values()):
        app.run(p)
    key = expected(app, pid)[-1]
    r = app.client.post(
        f"/api/portfolios/{pid}/savings-expectations/confirm",
        params={"key": key},
        json={"price": "20", "quantity": "5"},
    )
    assert r.status_code == 201, r.text
    for sid in ids.values():
        app.run(sid)
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert app.ledger.state(ids["keep"]).positions()["STK"] == D("5")
    buys = [e for e in app.ledger.events(ids["switch"]) if isinstance(e, Buy)]
    assert (buys[-1].instrument_id, buys[-1].event_time.date()) == (WORLD, later)


@pytest.mark.parametrize("spare", [D("500"), D(0)])
@pytest.mark.parametrize("simulated_first", [True, False])
def test_the_brokers_execution_of_an_auto_booked_instalment_is_bought_once(
    app: App, spare: D, simulated_first: bool
) -> None:
    """Auto-confirm: the depot keeps its simulated deposit and takes the broker's purchase."""
    pid = depot(app, savings_plans=[PLAN], auto_confirm=True)
    if spare:
        book(app, pid, kind="deposit", day="2021-03-02", amount=str(spare))
    ids = alternatives(app, pid, "keep", "switch") if simulated_first else {}
    done = book(app, pid, kind="savings_plan", day="2021-04-02", instrument_id="FND",
                quantity="3.2", price="31.00", fee="0.80")  # fmt: skip
    ids = ids or alternatives(app, pid, "keep", "switch")

    def april(sid: str) -> list[tuple[str, D, D]]:
        return [
            (e.instrument_id, e.quantity, e.price)
            for e in app.ledger.events(sid)
            if isinstance(e, Buy) and e.event_time.date() == date(2021, 4, 2)
        ]

    def assert_once() -> None:
        assert_keep_equals_depot(app, pid, ids["keep"])
        assert april(ids["keep"]) == april(pid)
        for sid in ids.values():
            assert not [d for d in list_decisions(app.app.state.engine, sid)
                        if d.outcome == "rejected"]  # fmt: skip
            assert deposits(app, sid) == deposits(app, pid) == spare + 600

    assert_once()
    assert april(ids["keep"]) == [("FND", D("3.2"), D("31.00"))]
    assert april(ids["switch"]) == [(WORLD, D("2"), D("50"))]  # 100.00, once
    sim = Simulator(app.ledger, app.store, app.app.state.engine)
    assert shadows.sync_cashflows(sim, pid, advance=True) == []  # stable

    # Cancelled: the depot keeps the money and gets no simulated purchase back.
    r = app.client.post(
        f"/api/portfolios/{pid}/real-bookings/{done['sequences'][0]}/reverse", json={}
    )
    assert r.status_code == 201, r.text
    assert_once()
    assert april(pid) == april(ids["keep"]) == []
    # The switch invests idle money by its own rule, as any deposit: 100.00 less the order fee.
    assert april(ids["switch"]) == [(WORLD, D("1.98"), D("50"))]

    # Entered again, with more than the plan pays: the switch invests the instalment once.
    if spare:
        book(app, pid, kind="savings_plan", day="2021-04-02", instrument_id="FND",
             quantity="3.3", price="31.00", fee="0.80")  # fmt: skip
        assert_once()
        assert [(i, q * p) for i, q, p in april(ids["switch"])] == [(WORLD, D("100"))]


def test_a_shadow_that_bought_a_replaced_instalment_itself_is_simulated_again(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = depot(app, savings_plans=[PLAN], auto_confirm=True)
    done = book(app, pid, kind="savings_plan", day="2021-04-02", instrument_id="FND",
                quantity="3.2", price="31.00", fee="0.80")  # fmt: skip
    r = app.client.post(
        f"/api/portfolios/{pid}/real-bookings/{done['sequences'][0]}/reverse", json={}
    )
    assert r.status_code == 201, r.text
    with monkeypatch.context() as m:
        m.setattr(Simulator, "replaced_instalments", lambda self, source: {})
        ids = alternatives(app, pid, "keep")
    sim = Simulator(app.ledger, app.store, app.app.state.engine)
    assert shadows.sync_cashflows(sim, pid, advance=True) == [ids["keep"]]
    assert_keep_equals_depot(app, pid, ids["keep"])


def test_a_lagging_alternative_does_not_cut_the_reports_period(app: App) -> None:
    pid = depot(app)
    ids = alternatives(app, pid, "keep")
    later = date(2021, 9, 3)
    for iid, close in (("FND", "30"), (WORLD, "50")):
        app.bars(iid, {later: close})
    app.run(pid)  # the depot only
    for body in ({}, {"end": later.isoformat()}):
        out = report(app, portfolio_ids=[pid], export=False, **body)
        assert out["period"]["end"] == later.isoformat()
        assert [a["id"] for a in out["agents"]] == [pid]
        (left,) = out["left_out"]
        assert (left["id"], left["last_day"]) == (ids["keep"], DAYS[-1].isoformat())
    r = app.client.post("/api/comparison", json={"portfolio_ids": [pid], "export": True})
    for kind in ("md", "html"):
        written = (app.app.state.data_dir / r.json()["files"][kind]).read_text(encoding="utf-8")
        assert f"{left['name']}: 01.03.2021 – 02.08.2021" in written.replace("&#x27;", "'")
    # A period the alternative covers includes it; so does a run that brought it up to date.
    out = report(app, portfolio_ids=[pid], end=DAYS[-1].isoformat())
    assert [a["id"] for a in out["agents"]] == [pid, ids["keep"]] and "left_out" not in out
    app.run(ids["keep"])
    out = report(app, portfolio_ids=[pid])
    assert [a["id"] for a in out["agents"]] == [pid, ids["keep"]] and "left_out" not in out


def test_the_world_etf_buys_a_replaced_instalment_once(app: App) -> None:
    pid = depot(app, savings_plans=[PLAN], auto_confirm=True)
    alternatives(app, pid, "keep")  # brings the world ETF into the report
    book(app, pid, kind="savings_plan", day="2021-04-02", instrument_id="FND",
         quantity="3.2", price="31.00", fee="0.80")  # fmt: skip
    (bench,) = report(app, portfolio_ids=[pid])["benchmarks"]  # with alternatives: the world ETF
    # 3000.00 less the 1.00 order fee of the first purchase, + 6 x 100.00 at the free plan fee.
    assert bench["final_value"] == "3599.00"
    assert not [t for t in bench["decisions"]["by_type"] if t["outcome"] == "rejected"]


LATER = [date(2021, 9, 2), date(2021, 10, 4), date(2021, 11, 2)]


def book_broker_entries(app: App, pid: str, auto: bool = False) -> None:
    """A dividend with tax, a fee without a trade, a position correction and a confirmed
    execution, each through the form the app has for it."""
    if auto:  # the depot booked April itself; the broker's execution replaces the purchase
        book(app, pid, kind="savings_plan", day="2021-04-02", instrument_id="FND",
             quantity="3.2", price="31.00", fee="0.80")  # fmt: skip
    book(app, pid, kind="dividend", day="2021-06-02", instrument_id="STK",
         gross="200.00", kapest="49.00", soli="2.69")  # fmt: skip
    book(app, pid, kind="fee", day="2021-07-02", amount="3.00")
    csv = f"isin,quantity,avg_cost\n{FUND_ISIN},101,10.00\n{STOCK_ISIN},100,10.00\n"
    r = app.client.post(
        f"/api/portfolios/{pid}/reconcile/book",
        json={"csv": csv, "isins": [FUND_ISIN], "as_of": "2021-07-02"},
    )
    assert r.status_code == 201, r.text
    if not auto:
        confirm(app, pid, expected(app, pid)[0])


def later_runs(app: App, pids: list[str]) -> None:
    for day in LATER[:2]:
        for iid, close in (("FND", "30"), ("STK", "20"), (WORLD, "50")):
            app.bars(iid, {day: close})
        for p in pids:
            app.run(p)


def copies(app: App, pid: str) -> dict[type[LedgerEvent], int]:
    kinds = (Buy, Fee, DividendPaid, PositionCorrection, TaxPaid)
    found = [e for e in app.ledger.events(pid) if (e.causation_id or "").startswith("mirror:")]
    return {k: sum(isinstance(e, k) for e in found) for k in kinds}


def broker_depot(app: App, auto: bool = False) -> str:
    held = [
        position(FUND_ISIN, "100", "10", acquired="2019-01-01"),
        position(STOCK_ISIN, "100", "10", acquired="2019-01-01"),
    ]
    pid = depot(app, held, savings_plans=[PLAN], freistellungsauftrag_share="0", auto_confirm=auto)
    book(app, pid, kind="deposit", day="2021-03-02", amount="500.00")  # spare cash
    return pid


# Buy and its fee, the fee without a trade, the dividend with KapESt and Soli, the correction.
ONCE = {Buy: 1, Fee: 2, DividendPaid: 1, PositionCorrection: 1, TaxPaid: 2}


@pytest.mark.parametrize("auto", [False, True])
def test_later_runs_book_each_broker_entry_once(app: App, auto: bool) -> None:
    pid = broker_depot(app, auto)
    ids = alternatives(app, pid, "keep", "switch", "rebalance", "hybrid")
    book_broker_entries(app, pid, auto)
    assert copies(app, ids["keep"]) == ONCE
    others = [sid for kind, sid in ids.items() if kind != "keep"]
    taken = [copies(app, sid) for sid in others]  # they buy with the confirmed execution
    assert all(t[Buy] == 1 for t in taken)
    later_runs(app, [pid, *ids.values()])
    assert [copies(app, sid) for sid in others] == taken
    assert copies(app, ids["keep"]) == ONCE
    assert_keep_equals_depot(app, pid, ids["keep"])
    # FND 101 + 3.2 units at 30, STK 100 at 20; 500.00 + 200.00 - 51.69 - 3.00 cash
    # auto-confirm: the correction sets 101 units on 2 July, then August to October buy
    # 3 x 3.333333 more: 110.999999 units at 30
    assert compare(app, pid)["depot"]["value"] == ("5975.31" if auto else "5771.31")
    sim = Simulator(app.ledger, app.store, app.app.state.engine)
    assert shadows.sync_cashflows(sim, pid, advance=True) == []  # stable


@pytest.mark.parametrize("spare", [True, False])
def test_a_shadow_holding_a_copy_twice_is_simulated_again(
    app: App, monkeypatch: pytest.MonkeyPatch, spare: bool
) -> None:
    """A run that took the copies over again is thrown away by the next sync; without spare
    cash the repeated purchase only left a rejected record, which counts too."""
    pid = broker_depot(app) if spare else depot(app, savings_plans=[PLAN])
    ids = alternatives(app, pid, "keep")
    if spare:
        book_broker_entries(app, pid)
    else:
        confirm(app, pid, expected(app, pid)[0])
    with monkeypatch.context() as m:  # the rule before the fix: only ``data_ref`` counted
        m.setattr(
            Simulator,
            "mirrored_keys",
            staticmethod(lambda events: {e.data_ref for e in events if e.data_ref}),
        )
        later_runs(app, [pid, ids["keep"]])

    def rejected() -> list[str]:
        records = list_decisions(app.app.state.engine, ids["keep"])
        return [str(d.reason_key) for d in records if d.outcome == "rejected"]

    if spare:
        assert copies(app, ids["keep"])[DividendPaid] == 3
    else:
        assert copies(app, ids["keep"])[Buy] == 1 and rejected()
    sim = Simulator(app.ledger, app.store, app.app.state.engine)
    assert shadows.sync_cashflows(sim, pid, advance=True) == [ids["keep"]]
    assert_keep_equals_depot(app, pid, ids["keep"])
    assert not rejected()
    assert shadows.sync_cashflows(sim, pid, advance=True) == []
