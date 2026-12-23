"""Opening positions of an existing depot (#256); expected values are hand-computed."""

import asyncio
import json
import time
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.ledger_service import LedgerService, encode_event
from foliosimlab.app.server import create_app
from foliosimlab.core.events import Buy, Sell, TaxPaid, TransferIn
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind, FundTaxType
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.mcp.server import make_mcp
from foliosimlab.research.benchmarks import BenchmarkRef, BenchmarkRegistry
from foliosimlab.research.comparison import build_comparison
from foliosimlab.sim.counterfactual import Alternative, run_counterfactual
from foliosimlab.sim.opening import OpeningCsvError, parse_opening_csv

NOW = datetime(2024, 1, 1, tzinfo=UTC)
START = date(2021, 3, 1)
DAYS = [date(2021, 3, 1), date(2021, 3, 2), date(2021, 3, 3), date(2021, 4, 1)]


class App:
    """A server on a scratch data directory with synthetic instruments and prices."""

    def __init__(self, path: Path) -> None:
        self.app = create_app(path)
        self.client = TestClient(self.app)
        self.store = MarketStore(path)
        self.ledger = LedgerService(self.app.state.engine)

    def instrument(
        self, iid: str, isin: str, kind: DataType = DataType.EQUITY, currency: str = "EUR"
    ) -> None:
        fund = FundTaxType.EQUITY_FUND if kind is DataType.ETF else None
        InstrumentMaster(self.app.state.engine).upsert(
            Instrument(iid, f"Synthetic {iid}", currency, kind, isin, fund)
        )

    def bars(self, iid: str, closes: dict[date, str]) -> None:
        self.store.write_bars(
            [Bar(iid, d, D(c), D(1), None, "t", f"t:{d}") for d, c in closes.items()], NOW
        )

    def action(self, iid: str, day: date, kind: CorporateActionKind, value: str) -> None:
        self.store.write_actions([CorporateAction(iid, day, kind, D(value), "t", f"t:{day}")], NOW)

    def post(self, **config: Any) -> Any:
        body = {"start_date": START.isoformat(), "start_capital": "0", **config}
        return self.client.post("/api/portfolios", json={"name": "Depot", "config": body})

    def create(self, **config: Any) -> str:
        r = self.post(**config)
        assert r.status_code == 201, r.text
        return str(r.json()["portfolio_id"])

    def advance(self, pid: str, to: date | None = None) -> dict[str, Any]:
        r = self.client.post(
            f"/api/portfolios/{pid}/advance", json={"to": to.isoformat() if to else None}
        )
        assert r.status_code == 202, r.text
        job = r.json()
        while job["state"] == "running":
            time.sleep(0.01)
            job = self.client.get(f"/api/jobs/{job['job_id']}").json()
        return dict(job)

    def run(self, pid: str, to: date | None = None) -> None:
        job = self.advance(pid, to)
        assert job["state"] == "done", job

    def get(self, path: str) -> Any:
        r = self.client.get(f"/api/portfolios/{path}")
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
def app(tmp_path: Path) -> App:
    a = App(tmp_path)
    a.instrument("AAA", "DE000SYNTH01")
    a.instrument("BBB", "DE000SYNTH02")
    a.bars("AAA", {DAYS[0]: "30", DAYS[1]: "33", DAYS[2]: "33", DAYS[3]: "33"})
    a.bars("BBB", {d: "10" for d in DAYS})
    return a


def position(
    isin: str = "DE000SYNTH01", quantity: str = "100", avg_cost: str = "10", **kw: Any
) -> dict[str, Any]:
    return {"isin": isin, "quantity": quantity, "avg_cost": avg_cost, **kw}


def test_booking_cost_lot_and_replay(app: App) -> None:
    pid = app.create(
        opening_positions=[
            # 3.333333 * 12.345 = 41.149995885 -> 41.15 (half-even to cents)
            position(quantity="3.333333", avg_cost="12.345", acquired="2019-05-17"),
            position("DE000SYNTH02", "7", "9.5"),
        ]
    )
    app.run(pid)
    first, second = [e for e in app.ledger.events(pid) if isinstance(e, TransferIn)]
    assert (first.cost.amount, first.value.amount) == (D("41.15"), D("100.00"))  # 99.99999 -> 100
    assert (second.cost.amount, second.value.amount) == (D("66.50"), D("70.00"))
    state = app.ledger.state(pid)
    assert [(x.instrument_id, x.quantity, x.cost, x.acquired_at.date()) for x in state.lots] == [
        ("AAA", D("3.333333"), D("41.15"), date(2019, 5, 17)),
        ("BBB", D("7"), D("66.50"), date(2020, 12, 31)),  # unknown: before the start year
    ]
    assert state.cash == {}  # no money moved
    events = app.ledger.events(pid)
    assert app.ledger.rebuild(pid).to_dict() == state.to_dict()
    assert [encode_event(e) for e in app.ledger.events(pid)] == [encode_event(e) for e in events]
    app.run(pid)  # booked once only
    assert len(app.ledger.events(pid)) == len(events)

    holdings = app.get(f"{pid}/holdings")
    assert [h["cost_basis_averaged"] for h in holdings] == [True, True]
    assert [h["lots"][0]["acquired_unknown"] for h in holdings] == [False, True]
    flags = app.get(f"{pid}/performance")["valuations"][-1]["flags"]
    assert {"opening_cost_basis_averaged", "opening_acquisition_date_unknown"} <= set(flags)
    kinds = [d["kind"] for d in app.get(f"{pid}/decisions")]
    assert kinds[:2] == ["opening", "opening"]


def test_tax_on_a_later_sale_uses_the_given_cost(app: App) -> None:
    # 100 shares, average cost 10.00 -> basis 1000.00. Cash merger at 30.00 -> 3000.00,
    # gain 2000.00 - Sparer-Pauschbetrag 1000.00 (§ 20 Abs. 9 EStG, from 2023; 801.00 in 2021)
    # -> 1199.00; KapESt 25 % = 299.75 (§ 32d Abs. 1 EStG), Soli 5.5 % = 16.49 (16.48625).
    app.action("AAA", DAYS[1], CorporateActionKind.CASH_MERGER, "30")
    pid = app.create(instruments=["BBB"], opening_positions=[position()])
    app.run(pid)
    taxes = {e.kind: e.amount.amount for e in app.ledger.events(pid) if isinstance(e, TaxPaid)}
    assert taxes == {"kapest": D("299.75"), "soli": D("16.49")}
    realised = app.ledger.state(pid).realised
    assert [(r.cost, r.proceeds) for r in realised] == [(D("1000.00"), D("3000.00"))]


def test_opening_value_is_not_performance(app: App) -> None:
    pid = app.create(opening_positions=[position()], start_capital="500")
    app.run(pid)
    perf = app.get(f"{pid}/performance")
    # Day 1: 100 * 30 + 500 = 3500 is the start value; 30 -> 33 afterwards: 3800 / 3500 - 1.
    assert [v["value"] for v in perf["valuations"]] == ["3500.00", "3800.00", "3800.00", "3800.00"]
    assert D(perf["metrics"]["twr"]) == (D(3800) / D(3500) - 1).quantize(D("1e-10"))
    # Money-weighted: -3500 on 1 March, +3800 on 1 April (31 days): (38/35) ** (365/31) - 1.
    assert D(perf["metrics"]["xirr"]) == pytest.approx(
        D((38 / 35) ** (365 / 31) - 1), rel=D("1e-8")
    )


def test_continues_with_savings_plan(app: App) -> None:
    pid = app.create(
        opening_positions=[position()],
        instruments=["BBB"],
        savings_amount="50",
        savings_day=1,
        strategy={"kind": "passive", "instrument": "BBB"},
    )
    app.run(pid)
    buys = [e for e in app.ledger.events(pid) if isinstance(e, Buy)]
    assert [b.instrument_id for b in buys] == ["BBB", "BBB"]
    positions = {p["instrument_id"]: D(p["quantity"]) for p in app.get(pid)["positions"]}
    assert positions["AAA"] == 100 and positions["BBB"] > 0


def test_not_tradable_is_never_sold(app: App) -> None:
    pid = app.create(
        instruments=["BBB"],
        start_capital="100",
        opening_positions=[position(tradable=False)],
        strategy={"kind": "target_weights", "weights": {"AAA": "0.5", "BBB": "0.5"}},
        withdrawal={"amount": "500", "day": 2, "start": "2021-03"},
    )
    app.run(pid)
    events = app.ledger.events(pid)
    assert not [e for e in events if isinstance(e, Sell) and e.instrument_id == "AAA"]
    assert not [e for e in events if isinstance(e, Buy) and e.instrument_id == "AAA"]
    assert app.get(pid)["withdrawal_status"] == "shortfall"  # the depot cannot be drawn on
    assert app.get(f"{pid}/holdings")[0]["tradable"] is False
    last = app.get(f"{pid}/performance")["valuations"][-1]
    assert "opening_position_not_tradable" in last["flags"]
    assert "performance.not_tradable_not_liquidated" in last["flags"]
    assert D(last["value"]) - D(last["cash"]) - D(app.get(f"{pid}/holdings")[-1]["value"]) >= 0
    out = app.client.post(f"/api/portfolios/{pid}/optimise", json={"objective": "min_variance"})
    assert "AAA" not in out.json().get("weights", {})


@pytest.mark.parametrize("price,value", [("0", "0"), ("2.5", "250")])
def test_manual_price_without_any_market_data(app: App, price: str, value: str) -> None:
    app.instrument("GONE", "DE000SYNTH09")
    pid = app.create(
        instruments=["BBB"],
        start_capital="100",
        opening_positions=[position("DE000SYNTH09", tradable=False, manual_price=price)],
    )
    app.run(pid)
    held = app.get(f"{pid}/holdings")[0]
    assert (D(held["value"]), held["price_status"]) == (D(value), "ok")
    assert D(app.get(pid)["total_value"]) == 100 + D(value)
    assert app.get(f"{pid}/risk")["status"] != "incomplete"


def test_delisted_position_keeps_its_last_close_and_follows_splits(app: App) -> None:
    app.instrument("OLD", "DE000SYNTH08")
    app.bars("OLD", {date(2020, 1, 2): "8"})
    app.action("OLD", DAYS[1], CorporateActionKind.SPLIT, "2")
    pid = app.create(
        instruments=["BBB"],
        opening_positions=[position("DE000SYNTH08", tradable=False)],
    )
    app.run(pid)
    held = app.get(f"{pid}/holdings")[0]
    assert (D(held["quantity"]), D(held["value"])) == (D(200), D(800))  # 200 * 8 / 2
    assert held["price_date"] == "2020-01-02"
    assert held["price_status"] == "stale"
    assert held["price_age"] == (DAYS[-1] - date(2020, 1, 2)).days
    assert held["day_change"] is None  # a split makes the closes incomparable


@pytest.mark.parametrize("tradable", [True, False])
def test_missing_price_stops_visibly_and_books_nothing(app: App, tradable: bool) -> None:
    app.instrument("GONE", "DE000SYNTH09")
    pid = app.create(
        instruments=["BBB"],
        start_capital="100",
        opening_positions=[position("DE000SYNTH09", tradable=tradable)],
    )
    job = app.advance(pid)
    assert job["state"] == "failed"
    assert "sim.opening_price_missing:GONE:2021-03-01" in job["error"]
    assert app.ledger.events(pid) == []


def test_fund_position_flags_and_later_vorabpauschale(app: App) -> None:
    app.instrument("ETF", "DE000SYNTH03", DataType.ETF)
    app.bars("ETF", {date(2023, 1, 2): "100", date(2023, 12, 29): "110", date(2024, 1, 2): "110"})
    pid = app.create(
        start_date="2023-01-02",
        opening_positions=[position("DE000SYNTH03", "1000", "50", acquired="2015-01-01")],
    )
    app.run(pid)
    flags = set(app.get(f"{pid}/performance")["valuations"][-1]["flags"])
    assert {
        "opening_prior_vorabpauschale_not_modelled",
        "pre_2018_fund_taxation_not_modelled",
    } <= flags
    # § 18 Abs. 1 InvStG: 1000 * 100 * 0.7 * 2.55 % = 1785.00 (held all year), 70 % taxable
    # (§ 20 InvStG) = 1249.50; less 1000 allowance = 249.50 -> KapESt 62.38 (62.375 half-even).
    taxes = {e.kind: e.amount.amount for e in app.ledger.events(pid) if isinstance(e, TaxPaid)}
    assert taxes["kapest"] == D("62.38")


def test_counterfactual_replay_reproduces_the_opening(app: App) -> None:
    pid = app.create(opening_positions=[position()], start_capital="500")
    app.run(pid)
    engine, store = app.app.state.engine, app.store
    out = run_counterfactual(engine, store, pid, Alternative("replay"), START)
    assert out["actual"] == out["counterfactual"]
    assert out["diverging_decisions"] == []


def split_calendar(app: App, earlier: dict[date, str]) -> str:
    """AAA's exchange is closed on the start day, BBB's is open (#264)."""
    app.instrument("CCC", "DE000SYNTH04")
    app.bars("CCC", {**earlier, date(2021, 3, 2): "33"})
    return app.create(
        start_capital="500",
        opening_positions=[position("DE000SYNTH04"), position("DE000SYNTH02", "7")],
    )


def opening_info(app: App, pid: str) -> dict[str, Any]:
    with app.app.state.engine.connect() as c:
        rows = c.execute(text("SELECT payload FROM decision WHERE portfolio_id=:p AND "
                              "kind='opening'"), {"p": pid}).scalars().all()  # fmt: skip
    return {p["instrument_id"]: p for p in map(json.loads, rows)}


def test_exchange_closed_on_the_first_day_uses_the_earlier_close(app: App) -> None:
    pid = split_calendar(app, {date(2021, 2, 26): "30"})
    app.run(pid)
    ccc, bbb = [e for e in app.ledger.events(pid) if isinstance(e, TransferIn)]
    assert (ccc.value.amount, ccc.price, ccc.data_ref) == (
        D("3000.00"),
        D(30),
        "bar:t:CCC:2021-02-26",
    )
    assert ccc.event_time.date() == START
    assert bbb.value.amount == D("70.00")
    info = opening_info(app, pid)
    assert (info["CCC"]["price_date"], info["BBB"]["price_date"]) == ("2021-02-26", "2021-03-01")
    # 100 * 30 + 7 * 10 + 500 = 3570; next day CCC closes at 33.
    values = [v["value"] for v in app.get(f"{pid}/performance")["valuations"]]
    assert values[:2] == ["3570.00", "3870.00"]
    assert app.ledger.rebuild(pid).to_dict() == app.ledger.state(pid).to_dict()
    sheet = app.client.get(f"/api/portfolios/{pid}/decisions/1/explanation")
    assert "Kursdatum" in sheet.text

    # The start day's bar arriving later does not change what a replay books.
    app.bars("CCC", {START: "99"})
    out = run_counterfactual(
        app.app.state.engine, app.store, pid, Alternative("replay"), date(2021, 4, 1)
    )
    assert out["actual"] == out["counterfactual"]
    assert out["diverging_decisions"] == []


@pytest.mark.parametrize("bar_day,booked", [(date(2021, 2, 24), True), (date(2021, 2, 23), False)])
def test_earlier_close_is_limited_by_staleness(app: App, bar_day: date, booked: bool) -> None:
    pid = split_calendar(app, {bar_day: "30"})
    job = app.advance(pid)
    assert job["state"] == ("done" if booked else "failed"), job
    assert bool(app.ledger.events(pid)) is booked


def test_position_without_an_earlier_close_stops_and_uses_no_later_price(app: App) -> None:
    pid = split_calendar(app, {})  # CCC trades from 2 March only
    job = app.advance(pid)
    assert job["state"] == "failed"
    assert "sim.opening_price_missing:CCC:2021-03-01" in job["error"]
    assert app.ledger.events(pid) == []


def test_split_between_the_earlier_close_and_the_start_date(app: App) -> None:
    # The quantity held at the start already counts the split: 100 * 30 / 2.
    app.action("CCC", date(2021, 2, 26), CorporateActionKind.SPLIT, "2")
    pid = split_calendar(app, {date(2021, 2, 25): "30"})
    app.run(pid, START)
    ccc = next(e for e in app.ledger.events(pid) if isinstance(e, TransferIn))
    assert (ccc.price, ccc.value.amount, ccc.quantity) == (D(15), D("1500.00"), D(100))
    assert app.get(f"{pid}/performance")["valuations"][0]["value"] == "2070.00"


@pytest.mark.parametrize("bars", [{}, {date(2021, 2, 26): "30"}])
def test_no_trading_day_fails_visibly_until_data_arrives(app: App, bars: dict[date, str]) -> None:
    app.instrument("CCC", "DE000SYNTH04")
    app.bars("CCC", bars)
    pid = app.create(opening_positions=[position("DE000SYNTH04")])
    job = app.advance(pid)
    assert job["state"] == "failed", job
    assert job["error"] == "sim.opening_no_trading_day:2021-03-01"
    assert app.ledger.events(pid) == [] and app.get(pid)["last_day"] is None
    app.bars("CCC", {START: "31"})
    app.run(pid)
    assert app.ledger.events(pid)[0].value.amount == D("3100.00")  # type: ignore[attr-defined]


def test_depot_of_a_position_without_any_bars_is_never_done_empty(app: App) -> None:
    app.instrument("GONE", "DE000SYNTH09")
    pid = app.create(
        opening_positions=[position("DE000SYNTH09", tradable=False, manual_price="2.5")]
    )
    job = app.advance(pid)
    assert (job["state"], job["error"]) == ("failed", "sim.opening_no_trading_day:2021-03-01")


@pytest.mark.parametrize(
    "start,today,status",
    [
        (START, date(2021, 2, 1), "ok"),  # future start
        (date(2021, 3, 6), date(2021, 3, 7), "ok"),  # Saturday, checked on Sunday
        (date(2021, 4, 2), date(2021, 4, 7), "ok"),  # Good Friday, Easter Monday closed
        (date(2021, 3, 6), date(2021, 3, 11), "ok"),
        (date(2021, 3, 6), date(2021, 3, 12), "failed"),
        (START, date(2021, 6, 1), "failed"),
    ],
)
def test_scheduler_waits_until_prices_can_be_expected(
    app: App, start: date, today: date, status: str
) -> None:
    app.instrument("GONE", "DE000SYNTH09")
    app.create(
        start_date=start.isoformat(),
        opening_positions=[position("DE000SYNTH09", tradable=False, manual_price="1")],
    )
    scheduler = app.app.state.scheduler
    scheduler.clock = lambda: datetime.combine(today, datetime.min.time(), UTC)
    detail: dict[str, Any] = {"portfolios": []}
    scheduler._advance_all(detail)
    (item,) = detail["portfolios"]
    assert item["status"] == status
    if status == "failed":
        assert item["error"] == f"sim.opening_no_trading_day:{start.isoformat()}"


def test_benchmark_starts_with_the_depot_value_in_cash(app: App, tmp_path: Path) -> None:
    pid = app.create(instruments=["BBB"], opening_positions=[position()], start_capital="500")
    app.run(pid)
    file = tmp_path / "benchmarks.yaml"
    file.write_text(
        "benchmarks:\n  - {id: flat, version: 1, kind: single_instrument,\n"
        "     instruments: [BBB], rebalancing: cashflow, currency: EUR}\n",
        encoding="utf-8",
    )
    registry = BenchmarkRegistry(app.app.state.engine, file)
    registry.register(NOW)
    report = build_comparison(
        app.app.state.engine, app.store, registry, [pid], [BenchmarkRef("flat", 1)], now=NOW
    )
    # 100 shares * 30.00 + 500.00 cash
    assert D(report["conditions"]["benchmark_capital"]) == 3500
    assert report["conditions"]["benchmark_opening_as_cash"] is True


def test_opening_decision_is_explained(app: App) -> None:
    pid = app.create(opening_positions=[position(acquired="2019-05-17")])
    app.run(pid)
    r = app.client.get(f"/api/portfolios/{pid}/decisions/1/explanation")
    assert r.status_code == 200, r.text
    text = r.text
    assert "Übernahme aus Bestandsdepot" in text
    assert "Anschaffungskosten" in text


@pytest.mark.parametrize(
    "content,error",
    [
        ("", "1:empty"),
        ("isin,quantity\nA,1", "1:header"),
        ("isin,quantity,avg_cost,extra\n", "1:header"),
        ("isin,quantity,avg_cost\nA,1", "2:columns"),
        ("isin,quantity,avg_cost\n,1,1", "2:isin"),
        ("isin,quantity,avg_cost\nA,0,1", "2:quantity"),
        ("isin,quantity,avg_cost\nA,0.1234567,1", "2:quantity"),
        ("isin,quantity,avg_cost\nA,NaN,1", "2:quantity"),
        ("isin,quantity,avg_cost\nA,1,-1", "2:avg_cost"),
    ],
)
def test_csv_rejections(content: str, error: str) -> None:
    with pytest.raises(OpeningCsvError, match=f"opening.csv_invalid:{error}$"):
        parse_opening_csv(content)


# The three files of #328 and the form they have to equal.
ISO_CSV = "isin,quantity,avg_cost,acquired\nIE00B4L5Y983,12.5,78.40,2021-03-15\n"
GERMAN_CSV = (
    "isin;quantity;avg_cost;acquired\nIE00B4L5Y983;12,5;78,40;15.03.2021\n",
    "isin;quantity;avg_cost;acquired\nIE00B4L5Y983;12.5;78.40;2021-03-15\n",
    'isin,quantity,avg_cost,acquired\nIE00B4L5Y983,"12,5","78,40",15.03.2021\n',
    # BOM, CRLF, quoted header, blank rows of an Excel sheet before and after
    '\ufeff;;;\r\n"isin";"quantity";"avg_cost";"acquired"\r\n'
    "IE00B4L5Y983;12,5;78,40;15.03.2021\r\n;;;\r\n",
)


@pytest.mark.parametrize("content", GERMAN_CSV)
def test_csv_of_a_german_excel(content: str) -> None:
    assert parse_opening_csv(content) == parse_opening_csv(ISO_CSV)
    row = parse_opening_csv(content)[0]
    assert (str(row.quantity), str(row.avg_cost)) == ("12.5", "78.40")
    assert row.acquired == date(2021, 3, 15)


@pytest.mark.parametrize(
    "sep,cell,value",
    [
        (",", "1.234", "1.234"),
        (",", "1000.50", "1000.50"),
        (",", '"0,125"', "0.125"),
        (",", '"1234,567"', "1234.567"),
        (";", "1234.567", "1234.567"),
        (";", "1,234", "1.234"),
        (";", "1000,50", "1000.50"),
    ],
)
def test_csv_accepted_numbers(sep: str, cell: str, value: str) -> None:
    content = sep.join(("isin", "quantity", "avg_cost")) + "\n" + sep.join(("A", cell, cell))
    row = parse_opening_csv(content)[0]
    assert (str(row.quantity), str(row.avg_cost)) == (value, value)


@pytest.mark.parametrize(
    "sep,cell,code",
    [
        (";", "1.234", "format"),
        (";", "0.125", "format"),
        (";", "1.000,50", "format"),
        (";", "1,000.50", "format"),
        (";", "1.000.000", "format"),
        (";", "1 000", "format"),
        (";", "78,40 €", "format"),
        (";", "1e3", "format"),
        (";", "12,", "format"),
        (";", "", "format"),
        (",", '"1,234"', "format"),
        (",", '"1.000,50"', "format"),
        (",", "abc", "format"),
        (";", "-1,5", "range"),
        (",", '"-1,5"', "range"),
    ],
)
@pytest.mark.parametrize("column", ["quantity", "avg_cost"])
def test_csv_refused_numbers(sep: str, cell: str, code: str, column: str) -> None:
    cells = {"quantity": "1", "avg_cost": "1", column: cell}
    content = sep.join(("isin", *cells)) + "\n" + sep.join(("A", *cells.values()))
    error = f"{column}_format" if code == "format" else column
    with pytest.raises(OpeningCsvError, match=f"opening.csv_invalid:2:{error}$"):
        parse_opening_csv(content)


@pytest.mark.parametrize(
    "content,error",
    [
        ("isin;quantity;avg_cost\nA;0;1", "2:quantity"),
        ("isin;quantity;avg_cost\nA;0,0000001;1", "2:quantity"),
        ("isin;quantity;avg_cost\nA;1,1234567;1", "2:quantity"),
        ("isin;quantity;avg_cost;acquired\nA;1;1;31.02.2021", "2:acquired"),
        ("isin,quantity,avg_cost,acquired\nA,1,1,31.02.2021", "2:acquired"),
        ("isin;quantity;avg_cost;acquired\nA;1;1;15.03.21", "2:acquired"),
        ("isin;quantity,avg_cost\nA;1;1", "1:header"),
        ("isin,quantity,avg_cost;acquired\nA,1,1", "1:header"),
        ("isin;quantity;avg_cost\nA,1,1", "2:columns"),
        ("isin,quantity,avg_cost\nA;1;1", "2:columns"),
        ("isin;quantity;avg_cost\n\nA;1;1\nB;1.234;1", "4:quantity_format"),
    ],
)
def test_csv_rejections_of_a_german_excel(content: str, error: str) -> None:
    with pytest.raises(OpeningCsvError, match=f"opening.csv_invalid:{error}$"):
        parse_opening_csv(content)


@pytest.mark.parametrize("content", GERMAN_CSV)
def test_german_csv_in_api(app: App, content: str) -> None:
    app.instrument("ETF", "IE00B4L5Y983")
    app.bars("ETF", {d: "80" for d in DAYS})
    parsed = app.client.post("/api/opening-positions/csv", json={"csv": content})
    assert parsed.json() == [
        {"isin": "IE00B4L5Y983", "quantity": "12.5", "avg_cost": "78.40", "acquired": "2021-03-15"}
    ]
    # acquired has to lie before the start date of this portfolio
    pid = app.create(opening_csv=content.replace("2021", "2020"))
    (stored,) = app.get(pid)["config"]["opening_positions"]
    assert (stored["quantity"], stored["avg_cost"]) == ("12.5", "78.40")
    assert stored["acquired"] == "2020-03-15"


def test_csv_import_in_api(app: App) -> None:
    text = (
        "\ufeffisin,quantity,avg_cost,acquired\r\n"
        "de000synth01,1.5,20,\r\n\r\n"
        "DE000SYNTH02,2,9,2020-02-03\r\n"
    )
    parsed = app.client.post("/api/opening-positions/csv", json={"csv": text})
    assert parsed.json() == [
        {"isin": "DE000SYNTH01", "quantity": "1.5", "avg_cost": "20", "acquired": None},
        {"isin": "DE000SYNTH02", "quantity": "2", "avg_cost": "9", "acquired": "2020-02-03"},
    ]
    pid = app.create(opening_csv=text)
    stored = app.get(pid)["config"]
    assert stored["instruments"] == ["AAA", "BBB"]
    assert [p["quantity"] for p in stored["opening_positions"]] == ["1.5", "2"]
    bad = app.client.post("/api/opening-positions/csv", json={"csv": "x"})
    assert (bad.status_code, bad.json()["detail"]) == (422, "opening.csv_invalid:1:header")


@pytest.mark.parametrize(
    "positions,detail",
    [
        ([position("XX0000000000")], "sim.isin_unknown:XX0000000000"),
        ([position("DE000SYNTH07")], "sim.currency_not_modelled:USD1"),
        ([position(), position()], "sim.invalid_config:opening positions must not repeat"),
        ([position(quantity="-1")], "sim.invalid_config:DE000SYNTH01"),
        ([position(acquired="2021-03-01")], "before the start date"),
        ([position(manual_price="1")], "only for positions marked not tradable"),
    ],
)
def test_api_rejects_bad_positions(app: App, positions: list[Any], detail: str) -> None:
    app.instrument("USD1", "DE000SYNTH07", currency="USD")
    r = app.post(opening_positions=positions)
    assert r.status_code == 422, r.text
    assert detail in r.json()["detail"]
    assert app.client.get("/api/portfolios").json() == []


def test_mcp_creates_an_existing_depot(app: App) -> None:
    server = make_mcp(app.app)
    config = {
        "start_date": "2021-03-01",
        "start_capital": "0",
        "opening_positions": [position(quantity="2.5")],
    }
    asyncio.run(server.call_tool("create_portfolio", {"name": "M", "config": config}))
    (listed,) = app.client.get("/api/portfolios").json()
    assert listed["config"]["opening_positions"][0]["quantity"] == "2.5"
