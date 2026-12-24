"""Real bookings on a real depot (#360); expected values are hand-computed in the comments.

Depot "Echt": 10 AAA taken over at 20.00 (cost 200.00) on 2021-03-01, closes 30 / 30 / 30 /
40 on 2021-03-01 / 02 / 03 / 04-01, freistellungsauftrag share 0 (no allowance: every gain is
taxed, so the engine's estimates are easy to see) unless a test says otherwise.
"""

import time
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.events import DividendPaid, Reversal
from foliosimlab.core.ledger import LedgerState
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind, FundTaxType
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore

NOW = datetime(2024, 1, 1, tzinfo=UTC)
START = date(2021, 3, 1)
D1, D2, D3, D4 = date(2021, 3, 1), date(2021, 3, 2), date(2021, 3, 3), date(2021, 4, 1)


class App:
    def __init__(self, path: Path) -> None:
        self.app = create_app(path)
        self.client = TestClient(self.app)
        self.store = MarketStore(path)
        self.engine = self.app.state.engine
        self.ledger = LedgerService(self.engine)
        master = InstrumentMaster(self.engine)
        master.upsert(Instrument("AAA", "Synthetic AAA", "EUR", DataType.EQUITY, "DE000SYNTH01"))
        master.upsert(Instrument("BBB", "Synthetic BBB", "EUR", DataType.EQUITY, "DE000SYNTH02"))
        master.upsert(
            Instrument(
                "FFF",
                "Synthetic fund",
                "EUR",
                DataType.ETF,
                "IE000SYNTH03",
                FundTaxType.EQUITY_FUND,
            )  # fmt: skip
        )
        self.bars("AAA", {D1: "30", D2: "30", D3: "30", D4: "40"})
        self.bars("BBB", {D1: "10", D2: "10", D3: "10", D4: "10"})

    def bars(self, iid: str, closes: dict[date, str]) -> None:
        self.store.write_bars(
            [Bar(iid, d, D(c), D(1), None, "t", f"t:{d}") for d, c in closes.items()], NOW
        )

    def create(self, name: str = "Echt", share: str = "0", **config: Any) -> str:
        body = {
            "start_date": START.isoformat(),
            "start_capital": "0",
            "opening_positions": [{"isin": "DE000SYNTH01", "quantity": "10", "avg_cost": "20"}],
            "freistellungsauftrag_share": share,
            **config,
        }
        r = self.client.post("/api/portfolios", json={"name": name, "config": body})
        assert r.status_code == 201, r.text
        pid = str(r.json()["portfolio_id"])
        self.run(pid)
        return pid

    def run(self, pid: str, to: date | None = None) -> None:
        r = self.client.post(
            f"/api/portfolios/{pid}/advance", json={"to": to.isoformat() if to else None}
        )
        assert r.status_code == 202, r.text
        job = r.json()
        while job["state"] == "running":
            time.sleep(0.01)
            job = self.client.get(f"/api/jobs/{job['job_id']}").json()
        assert job["state"] == "done", job

    def book(self, pid: str, **body: Any) -> dict[str, Any]:
        r = self.client.post(f"/api/portfolios/{pid}/real-bookings", json=body)
        assert r.status_code == 201, r.text
        return dict(r.json())

    def refuse(self, pid: str, status: int, key: str, **body: Any) -> None:
        r = self.client.post(f"/api/portfolios/{pid}/real-bookings", json=body)
        assert (r.status_code, r.json()["detail"].split(":")[0]) == (status, key), r.text

    def cash(self, pid: str) -> D:
        return self.ledger.state(pid).cash.get("EUR", D(0))

    def journal(self, pid: str) -> list[dict[str, Any]]:
        r = self.client.get(f"/api/portfolios/{pid}/journal")
        assert r.status_code == 200
        return list(r.json())

    def snapshots(self, pid: str) -> dict[str, tuple[int, int, int]]:
        with self.engine.connect() as c:
            rows = c.execute(
                text("SELECT day, cash_cents, positions_cents, total_cents "
                     "FROM valuation_snapshot WHERE portfolio_id=:p ORDER BY day"),
                {"p": pid},
            )  # fmt: skip
            return {r[0]: (r[1], r[2], r[3]) for r in rows}


@pytest.fixture
def app(tmp_path: Path) -> App:
    return App(tmp_path)


def deposit(app: App, pid: str, day: date, amount: str = "1000.00") -> None:
    app.book(pid, kind="deposit", day=day.isoformat(), amount=amount)


def test_buy_and_sell_with_the_brokers_tax(app: App) -> None:
    pid = app.create()
    deposit(app, pid, D2)
    # 5 x 31.00 = 155.00 + fee 1.50 -> lot cost 156.50, cash 1000 - 156.50 = 843.50
    app.book(pid, kind="buy", day=D2.isoformat(), instrument_id="AAA", quantity="5",
             price="31.00", fee="1.50")  # fmt: skip
    assert app.cash(pid) == D("843.50")
    # 12 x 35.00 = 420.00, fee 2.00. FIFO: 10 from the opening lot (cost 200.00), 2 from the
    # purchase (156.50 * 2/5 = 62.60). Fee pro rata: 2.00 * 10/12 = 1.67, rest 0.33.
    # proceeds 350.00 - 1.67 = 348.33 and 70.00 - 0.33 = 69.67; gains 148.33 + 7.07 = 155.40.
    # The engine would withhold 38.85 + 2.14; the broker withheld 38.00 + 2.09 + 0.00.
    done = app.book(pid, kind="sell", day=D3.isoformat(), instrument_id="AAA", quantity="12",
                    price="35.00", fee="2.00", kapest="38.00", soli="2.09",
                    kist="0.00")  # fmt: skip
    assert done["estimated_taxes"] == 0
    state = app.ledger.state(pid)
    # 843.50 + 420.00 - 2.00 - 38.00 - 2.09 = 1221.41
    assert state.cash == {"EUR": D("1221.41")}
    assert [(x.quantity, x.cost) for x in state.lots] == [(D("3"), D("93.90"))]
    assert sum((r.pnl for r in state.realised), D(0)) == D("155.40")
    # every derived table replays from the events
    assert app.ledger.rebuild(pid).to_dict() == state.to_dict()
    assert app.ledger.state(pid, datetime(2021, 3, 3, tzinfo=UTC)).to_dict() == state.to_dict()
    rows = {r["sequence"]: r for r in app.journal(pid)}
    real = [r for r in rows.values() if r["origin"] == "real"]
    assert [r["type"] for r in real] == ["Deposit", "Buy", "Fee", "Sell", "Fee"] + ["TaxPaid"] * 3
    assert not [r for r in rows.values() if r["origin"] == "estimate" and r["type"] == "TaxPaid"]


def test_a_tax_left_out_stays_an_estimate(app: App) -> None:
    pid = app.create()
    # 10 x 35 = 350.00 - cost 200.00 = gain 150.00 -> KapESt 37.50, Soli 2.0625 -> 2.06
    app.book(pid, kind="sell", day=D3.isoformat(), instrument_id="AAA", quantity="10",
             price="35.00", kapest="36.00")  # fmt: skip
    taxes = [r for r in app.journal(pid) if r["type"] == "TaxPaid"]
    assert [
        (t["payload"]["kind"], t["payload"]["amount"]["amount"], t["origin"]) for t in taxes
    ] == [
        ("kapest", "36.00", "real"),
        ("soli", "2.06", "estimate"),
    ]
    assert app.cash(pid) == D("350.00") - D("36.00") - D("2.06")


def test_an_entered_zero_replaces_the_estimate(app: App) -> None:
    pid = app.create()
    app.book(pid, kind="sell", day=D3.isoformat(), instrument_id="AAA", quantity="10",
             price="35.00", kapest="0", soli="0", kist="0")  # fmt: skip
    assert app.cash(pid) == D("350.00")
    assert all(t["origin"] == "real" for t in app.journal(pid) if t["type"] == "TaxPaid")
    app.run(pid)  # nothing is estimated again
    assert app.cash(pid) == D("350.00")


def test_dividend_with_withholding_replaces_the_estimate(app: App) -> None:
    app.store.write_actions(
        [CorporateAction("AAA", D2, CorporateActionKind.DIVIDEND, D("0.50"), "t", "t:div")], NOW
    )
    # an estimate a real depot booked before #401: simulated, then marked as the real depot
    body = {
        "start_date": START.isoformat(), "start_capital": "0", "freistellungsauftrag_share": "0",
        "opening_positions": [{"isin": "DE000SYNTH01", "quantity": "10", "avg_cost": "20"}],
        "dividend_mode": "payout",
    }  # fmt: skip
    r = app.client.post(
        "/api/portfolios", json={"name": "Alt", "kind": "simulation", "config": body}
    )
    assert r.status_code == 201, r.text
    pid = str(r.json()["portfolio_id"])
    app.run(pid)
    with app.engine.begin() as c:
        c.execute(text("UPDATE portfolio SET kind='real' WHERE id=:p"), {"p": pid})
    estimate = next(e for e in app.ledger.events(pid) if isinstance(e, DividendPaid))
    assert estimate.gross.amount == D("5.00")  # 10 x 0.50, booked on the ex-date
    # estimated tax: 5.00 * 25 % = 1.25, Soli 0.0688 -> 0.07; the 3.68 left are paid out (mode)
    assert app.cash(pid) == D("0.00")
    # the broker paid on 2021-03-03: 6.00 gross, 0.90 foreign withholding, KapESt 0.80,
    # Soli 0.04, KiSt 0.00 -> cash 6.00 - 0.90 - 0.84 = 4.26
    done = app.book(pid, kind="dividend", day=D3.isoformat(), instrument_id="AAA", gross="6.00",
                    withholding="0.90", kapest="0.80", soli="0.04", kist="0.00")  # fmt: skip
    assert estimate.sequence in done["reversed"]
    assert app.cash(pid) == D("4.26")
    paid = [e for e in app.ledger.events(pid) if isinstance(e, DividendPaid)]
    assert [(e.source, e.gross.amount, e.withholding.amount, e.net.amount) for e in paid] == [
        ("real", D("6.00"), D("0.90"), D("5.10"))
    ]
    assert paid[0].data_ref == estimate.data_ref  # the simulation does not book it again
    # a later update does not book the ex-date's dividend a second time
    app.bars("AAA", {date(2021, 5, 3): "40"})
    app.run(pid)
    assert len([e for e in app.ledger.events(pid) if isinstance(e, DividendPaid)]) == 1
    assert app.cash(pid) == D("4.26")
    states = app.journal(pid)
    old = next(r for r in states if r["sequence"] == estimate.sequence)
    assert old["reversed_by"] is not None and old["origin"] == "estimate"


def test_reversal_shows_both_and_restores_the_state(app: App) -> None:
    pid = app.create()
    deposit(app, pid, D2)
    before = app.ledger.state(pid).to_dict()
    done = app.book(pid, kind="buy", day=D3.isoformat(), instrument_id="AAA", quantity="5",
                    price="31.00")  # fmt: skip
    seq = done["sequences"][0]
    r = app.client.post(f"/api/portfolios/{pid}/real-bookings/{seq}/reverse", json={"reason": "x"})
    assert r.status_code == 201, r.text
    after = app.ledger.state(pid).to_dict()
    assert {k: v for k, v in after.items() if k != "last_sequence"} == {
        k: v for k, v in before.items() if k != "last_sequence"
    }
    rows = {x["sequence"]: x for x in app.journal(pid)}
    reversal = next(x for x in rows.values() if x["type"] == "Reversal")
    assert rows[seq]["reversed_by"] == reversal["sequence"] and rows[seq]["origin"] == "real"
    assert reversal["payload"]["reverses"] == seq and reversal["origin"] == "real"
    assert app.ledger.rebuild(pid).to_dict() == app.ledger.state(pid).to_dict()
    # twice, and what is not a real booking, is refused
    again = app.client.post(f"/api/portfolios/{pid}/real-bookings/{seq}/reverse", json={})
    assert (again.status_code, again.json()["detail"]) == (422, "real.already_reversed")
    nope = app.client.post(f"/api/portfolios/{pid}/real-bookings/1/reverse", json={})
    assert (nope.status_code, nope.json()["detail"]) == (422, "real.not_a_real_booking")
    # corrected: book it again with the right price
    app.book(pid, kind="buy", day=D3.isoformat(), instrument_id="AAA", quantity="5", price="30.00")
    assert app.cash(pid) == D("850.00")


def test_a_booking_on_a_past_day_updates_that_day_and_later_ones(app: App) -> None:
    pid = app.create()
    was = app.snapshots(pid)
    assert was["2021-03-02"] == (0, 30000, 30000)  # 10 x 30.00
    deposit(app, pid, D1)  # back-dated to the first day
    app.book(pid, kind="buy", day=D2.isoformat(), instrument_id="AAA", quantity="5", price="31.00")
    # 03-01: cash 1000.00, 10 x 30.00 = 300.00 -> 1300.00
    # 03-02+: cash 1000 - 155 = 845.00, 15 x 30.00 = 450.00 -> 1295.00; 04-01: 15 x 40 = 600
    assert app.snapshots(pid) == {
        "2021-03-01": (100000, 30000, 130000),
        "2021-03-02": (84500, 45000, 129500),
        "2021-03-03": (84500, 45000, 129500),
        "2021-04-01": (84500, 60000, 144500),
    }
    # the state of every day, replayed from the events

    def at(d: date) -> LedgerState:
        return app.ledger.state(pid, datetime(d.year, d.month, d.day, tzinfo=UTC))

    assert (at(D1).positions(), at(D1).cash) == ({"AAA": D(10)}, {"EUR": D("1000.00")})
    assert (at(D2).positions(), at(D2).cash) == ({"AAA": D(15)}, {"EUR": D("845.00")})
    # a sale on the past day 03-02 comes after the booked buy of 03-02 and before 03-03
    app.book(pid, kind="sell", day=D2.isoformat(), instrument_id="AAA", quantity="12",
             price="32.00", kapest="0", soli="0", kist="0")  # fmt: skip
    assert app.ledger.state(pid, datetime(2021, 3, 3, tzinfo=UTC)).positions() == {"AAA": D(3)}
    assert app.ledger.rebuild(pid).to_dict() == app.ledger.state(pid).to_dict()
    assert app.snapshots(pid)["2021-03-03"] == (84500 + 38400, 9000, 84500 + 38400 + 9000)
    summary = app.client.get(f"/api/portfolios/{pid}/summary").json()
    assert summary["kind"] == "real"
    holdings = app.client.get(f"/api/portfolios/{pid}/holdings").json()
    assert [h["quantity"] for h in holdings] == ["3.000000"] or [
        D(h["quantity"]) for h in holdings
    ] == [D(3)]


def test_estimated_taxes_after_a_booking_follow_the_new_events(app: App) -> None:
    # Allowance 801 * 0.125 = 100.125 -> 100.12 (half-even). Sale A (day 2): 5 x 35 - 100 = 75,
    # under the allowance: tax 0. Sale B (day 3): 5 x 40 = 200 - 100 = 100; cumulative 175 -
    # 100.12 = 74.88 -> KapESt 18.72, Soli 1.0296 -> 1.03; the tax of B alone is that.
    pid = app.create(share="0.125")
    a = app.book(pid, kind="sell", day=D2.isoformat(), instrument_id="AAA", quantity="5",
                 price="35.00")  # fmt: skip
    app.book(pid, kind="sell", day=D3.isoformat(), instrument_id="AAA", quantity="5",
             price="40.00")  # fmt: skip
    assert app.cash(pid) == D("175.00") + D("200.00") - D("18.72") - D("1.03")
    # sale A turns out to have been entered wrongly: B's estimated tax alone
    # (100 - 100.12 < 0: no tax) disappears with it
    r = app.client.post(f"/api/portfolios/{pid}/real-bookings/{a['sequences'][0]}/reverse", json={})
    assert r.status_code == 201, r.text
    assert app.cash(pid) == D("200.00")
    assert r.json()["estimated_taxes"] == 0
    estimated = [
        x for x in app.journal(pid) if x["type"] == "TaxPaid" and x["origin"] == "estimate"
    ]
    assert all(x["reversed_by"] is not None for x in estimated)


def test_real_taxes_are_not_touched_by_resettling(app: App) -> None:
    pid = app.create()
    app.book(pid, kind="sell", day=D2.isoformat(), instrument_id="AAA", quantity="5",
             price="35.00", kapest="10.00", soli="0.55", kist="0")  # fmt: skip
    cash = app.cash(pid)
    app.book(pid, kind="sell", day=D3.isoformat(), instrument_id="AAA", quantity="5",
             price="40.00")  # fmt: skip
    # B is taxed by the estimate; the engine's estimate of A is 75 * 25 % = 18.75 + 1.03; B's
    # share of the cumulative tax is (175 * 25 % = 43.75 + 2.41) - (18.75 + 1.03) = 26.38
    assert app.cash(pid) == cash + D("200.00") - D("26.38")
    real = [x for x in app.journal(pid) if x["origin"] == "real" and x["type"] == "TaxPaid"]
    assert [x["payload"]["amount"]["amount"] for x in real] == ["10.00", "0.55", "0.00"]


def test_refusals(app: App) -> None:
    pid = app.create()
    sim = app.create("Sim", opening_positions=[], start_capital="1000", instruments=["AAA"])
    app.client.patch(f"/api/portfolios/{sim}", json={"kind": "simulation"})
    app.refuse(sim, 409, "real.not_a_real_depot", kind="deposit", day=D2.isoformat(), amount="1")
    app.refuse(pid, 422, "real.after_last_day", kind="deposit", day="2021-04-02", amount="1")
    app.refuse(pid, 422, "real.before_start", kind="deposit", day="2021-02-28", amount="1")
    app.refuse(pid, 422, "real.cash_negative", kind="buy", day=D2.isoformat(),
               instrument_id="AAA", quantity="1", price="30")  # fmt: skip
    app.refuse(pid, 422, "real.position_too_small", kind="sell", day=D2.isoformat(),
               instrument_id="AAA", quantity="11", price="30")  # fmt: skip
    app.refuse(pid, 422, "real.amount_not_cents", kind="deposit", day=D2.isoformat(),
               amount="1.005")  # fmt: skip
    app.refuse(pid, 422, "real.instrument_not_in_depot", kind="buy",
               day=D2.isoformat(), instrument_id="BBB", quantity="1", price="10")  # fmt: skip
    app.refuse(pid, 422, "real.field_not_for_kind", kind="deposit", day=D2.isoformat(),
               amount="1", kapest="1")  # fmt: skip
    app.refuse(pid, 422, "real.must_be_positive", kind="deposit", day=D2.isoformat(), amount="0")
    # nothing of it was stored
    assert not [r for r in app.journal(pid) if r["origin"] == "real"]
    assert not [r for r in app.journal(sim) if r["origin"]]  # a simulation labels nothing


def test_a_fund_purchase_in_a_closed_year_is_not_modelled(app: App) -> None:
    # § 18 InvStG: the Vorabpauschale of 2021 is booked at the turn of the year without it
    app.bars("FFF", {D1: "100", date(2022, 1, 3): "110"})
    pid = app.create(instruments=["FFF"])
    app.bars("AAA", {date(2022, 1, 3): "40"})
    app.run(pid)
    deposit(app, pid, D2)
    app.refuse(pid, 422, "real.backdated_fund_closed_year", kind="buy", day=D2.isoformat(),
               instrument_id="FFF", quantity="1", price="100")  # fmt: skip
    app.refuse(pid, 422, "real.backdated_fund_closed_year", kind="dividend", day=D2.isoformat(),
               instrument_id="FFF", gross="1")  # fmt: skip
    # in the open year it is booked
    app.book(pid, kind="buy", day="2022-01-03", instrument_id="FFF", quantity="1", price="110")


def test_events_keep_their_origin_after_a_roundtrip(app: App) -> None:
    pid = app.create()
    deposit(app, pid, D2)
    events = app.ledger.events(pid, raw=True)
    assert [(type(e).__name__, e.source) for e in events if e.source == "real"] == [
        ("Deposit", "real")
    ]
    estimates = [e for e in events if e.source == "sim"]
    assert estimates and all("source" not in _payload(app, pid, e.sequence) for e in estimates)


def _payload(app: App, pid: str, sequence: int) -> dict[str, Any]:
    import json

    with app.engine.connect() as c:
        row = c.execute(
            text("SELECT payload FROM ledger_event WHERE portfolio_id=:p AND sequence=:s"),
            {"p": pid, "s": sequence},
        ).one()
    return dict(json.loads(row[0]))


def test_replay_ignores_cancelled_events_and_sorts_by_day() -> None:
    from foliosimlab.core.events import Buy, Deposit
    from foliosimlab.core.money import Money

    def t(day: int) -> datetime:
        return datetime(2021, 3, day, tzinfo=UTC)

    events = [
        Deposit(portfolio_id="p", sequence=1, event_time=t(1), amount=Money(D("100"), "EUR")),
        Buy(portfolio_id="p", sequence=2, event_time=t(3), instrument_id="A", quantity=D(1),
            price=D("10"), currency="EUR"),
        # booked later (sequence 3) for the day before
        Buy(portfolio_id="p", sequence=3, event_time=t(2), instrument_id="A", quantity=D(2),
            price=D("20"), currency="EUR"),
        Reversal(portfolio_id="p", sequence=4, event_time=t(3), reverses=2),
    ]  # fmt: skip
    state = LedgerState.replay("p", events)
    assert state.cash == {"EUR": D("60.00")}  # only the 2 x 20.00 purchase
    assert [(x.lot_id, x.quantity) for x in state.lots] == [(3, D(2))]
    assert state.last_sequence == 4
    assert LedgerState.replay("p", events[:3]).cash == {"EUR": D("50.00")}  # 100 - 40 - 10


def test_mcp_tool_records_and_reverses(app: App) -> None:
    import asyncio

    from foliosimlab.mcp.server import make_mcp

    pid = app.create()
    server = make_mcp(app.app)

    def call(name: str, args: dict[str, Any]) -> Any:
        out = asyncio.run(server.call_tool(name, args))
        assert not getattr(out, "isError", False), out
        return out

    call("record_real_transaction",
         {"portfolio_id": pid, "kind": "deposit", "day": "2021-03-02",
          "amount": "50.00"})  # fmt: skip
    assert app.cash(pid) == D("50.00")
    seq = max(r["sequence"] for r in app.journal(pid) if r["origin"] == "real")
    call("reverse_real_transaction", {"portfolio_id": pid, "sequence": seq})
    assert app.cash(pid) == D("0")
    sim = app.create("Sim2")
    app.client.patch(f"/api/portfolios/{sim}", json={"kind": "simulation"})
    refused = asyncio.run(server.call_tool("record_real_transaction",
        {"portfolio_id": sim, "kind": "deposit", "day": "2021-03-02", "amount": "5"}))  # fmt: skip
    assert getattr(refused, "isError", False)


def _proposal(app: App, pid: str, kind: str = "year_end_proposal") -> str:
    """A proposal decision as the advisory modules store it (their generation is tested there)."""
    from foliosimlab.decisions.records import DecisionRecord, insert_decisions

    did = f"prop-{kind}"
    with app.engine.begin() as c:
        insert_decisions(c, [DecisionRecord(did, pid, D2, 1, kind, "advisory", "proposed")])
    return did


def test_a_booking_from_an_accepted_proposal_is_linked_in_the_decision_log(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    from foliosimlab.api import portfolios

    monkeypatch.setattr(portfolios, "_today", lambda: D4)
    pid = app.create()
    did = _proposal(app, pid)
    sale = {"kind": "sell", "day": D3.isoformat(), "instrument_id": "AAA", "quantity": "2",
            "price": "30", "proposal_id": did}  # fmt: skip
    # not answered yet: refused, nothing booked, nothing linked
    app.refuse(pid, 422, "real.proposal_not_accepted", **sale)
    app.refuse(pid, 422, "real.proposal_unknown", **{**sale, "proposal_id": "nope"})
    assert not [r for r in app.journal(pid) if r["origin"] == "real"]
    r = app.client.post(f"/api/portfolios/{pid}/year-end/{did}/response",
                        json={"action": "accepted", "reason": "ok"})  # fmt: skip
    assert r.status_code == 200, r.text
    booked = app.book(pid, **sale)
    links = [d for d in app.client.get(f"/api/portfolios/{pid}/decisions").json()
             if d["kind"] == "proposal_booking"]  # fmt: skip
    assert len(links) == 1
    assert links[0]["outcome"] == "booked"
    assert links[0]["day"] == D4.isoformat()
    assert links[0]["payload"] == {"proposal_id": did, "sequences": booked["sequences"]}
    # the proposal and its answer are unchanged
    kinds = [d["kind"] for d in app.client.get(f"/api/portfolios/{pid}/decisions").json()]
    assert kinds.count("year_end_proposal") == 1
    assert kinds.count("year_end_response") == 1
    # a booking without a proposal links nothing
    app.book(pid, kind="deposit", day=D3.isoformat(), amount="1")
    after = app.client.get(f"/api/portfolios/{pid}/decisions").json()
    assert sum(d["kind"] == "proposal_booking" for d in after) == 1
