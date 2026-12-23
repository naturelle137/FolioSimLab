"""Savings plans of a real depot are expected until the broker's execution is entered (#381).

Depot "Echt": 10 AAA taken over (no cash), a plan of 100.00 per month into BBB on day 1. Closes of
BBB are 10.00 on 2021-03-01 .. 03 and 04-01; the instalments fall due on 2021-03-01 and 04-01.
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.app import notifications as notif
from foliosimlab.app import savings_expectations as exps
from foliosimlab.core.events import Buy, Deposit
from foliosimlab.perf.depot_summary import depot_summary
from foliosimlab.sim.engine import Simulator
from test_real_booking import D4, START, App

PLAN = {"instrument_id": "BBB", "amount": "100.00", "day": 1, "start": "2021-03"}


@pytest.fixture
def app(tmp_path: Path) -> App:
    return App(tmp_path)


def make(app: App, name: str = "Echt", opening: bool = True, **patch: Any) -> str:
    """Create without advancing, apply ``patch`` to the depot, then run to the last close."""
    body: dict[str, Any] = {
        "start_date": START.isoformat(), "start_capital": "0", "savings_plans": [PLAN],
        "freistellungsauftrag_share": "0",
        "instruments": ["BBB"],
    }  # fmt: skip
    if opening:
        body["opening_positions"] = [{"isin": "DE000SYNTH01", "quantity": "10", "avg_cost": "20"}]
    else:
        body["instruments"] = ["AAA", "BBB"]
        body["start_capital"] = "1000"
    r = app.client.post("/api/portfolios", json={"name": name, "config": body})
    assert r.status_code == 201, r.text
    pid = str(r.json()["portfolio_id"])
    if patch:
        assert app.client.patch(f"/api/portfolios/{pid}", json=patch).status_code == 200
    app.run(pid)
    return pid


def holdings(app: App, pid: str) -> dict[str, D]:
    return dict(app.ledger.state(pid).positions())


def expectations(app: App, pid: str, status: str | None = None) -> list[dict[str, Any]]:
    r = app.client.get(
        f"/api/portfolios/{pid}/savings-expectations", params={"status": status} if status else {}
    )
    assert r.status_code == 200
    return list(r.json())


def confirm(app: App, pid: str, key: str, **body: Any) -> Any:
    return app.client.post(
        f"/api/portfolios/{pid}/savings-expectations/confirm", params={"key": key}, json=body
    )


def test_each_plan_day_is_expected_and_nothing_is_booked(app: App) -> None:
    pid = make(app)
    rows = expectations(app, pid)
    assert [(e["due"], e["instrument_id"], e["amount"], e["status"]) for e in rows] == [
        ("2021-03-01", "BBB", "100.00", "expected"),
        ("2021-04-01", "BBB", "100.00", "expected"),
    ]
    assert rows[0]["name"] == "Synthetic BBB"
    # holdings and cash unchanged: 10 AAA, no BBB, no deposit, no purchase
    assert holdings(app, pid) == {"AAA": D("10")}
    assert app.cash(pid) == D("0")
    types = {e["type"] for e in app.journal(pid)}
    assert not types & {"Deposit", "Buy"}
    # a second run does not expect the same instalments again
    app.run(pid)
    assert len(expectations(app, pid)) == 2


def test_confirm_with_the_brokers_price_books_a_real_purchase(app: App) -> None:
    pid = make(app)
    key = expectations(app, pid)[0]["key"]
    # 9.8 x 10.20 = 99.96 + fee 0.04 = 100.00 paid in and spent: cash stays 0.00
    r = confirm(app, pid, key, price="10.20", quantity="9.8", fee="0.04")
    assert r.status_code == 201, r.text
    assert holdings(app, pid) == {"AAA": D("10"), "BBB": D("9.8")}
    assert app.cash(pid) == D("0.00")
    lots = [x for x in app.ledger.state(pid).lots if x.instrument_id == "BBB"]
    assert [(x.quantity, x.cost) for x in lots] == [(D("9.8"), D("100.00"))]  # 99.96 + fee 0.04
    journal = app.journal(pid)
    buy = next(e for e in journal if e["type"] == "Buy")
    assert (buy["origin"], buy["payload"]["price"], buy["event_time"][:10]) == (
        "real", "10.20", "2021-03-01",
    )  # fmt: skip
    assert buy["savings_plan_execution"] is True
    assert next(e for e in journal if e["type"] == "Deposit")["origin"] == "real"
    assert [e["status"] for e in expectations(app, pid)] == ["confirmed", "expected"]
    # closed: it cannot be confirmed twice
    again = confirm(app, pid, key, price="10", quantity="10")
    assert (again.status_code, again.json()["detail"]) == (422, "real.expectation_closed")
    # cancelling the purchase takes the deposit with it and expects the instalment again
    rev = app.client.post(f"/api/portfolios/{pid}/real-bookings/{buy['sequence']}/reverse", json={})
    assert rev.status_code == 201, rev.text
    assert holdings(app, pid) == {"AAA": D("10")}
    assert app.cash(pid) == D("0")
    assert [e["status"] for e in expectations(app, pid)] == ["expected", "expected"]


def test_confirm_refuses_what_the_depot_cannot_hold(app: App) -> None:
    pid = make(app)
    key = expectations(app, pid)[0]["key"]
    bad = confirm(app, pid, key, price="10", quantity="0")
    assert (bad.status_code, bad.json()["detail"]) == (422, "real.must_be_positive:quantity")
    unknown = confirm(app, pid, "savings:9:2021-03", price="10", quantity="1")
    assert (unknown.status_code, unknown.json()["detail"]) == (422, "real.expectation_unknown")
    assert expectations(app, pid, "expected")[0]["key"] == key  # still open
    assert holdings(app, pid) == {"AAA": D("10")}


def test_failed_closes_the_expectation_without_a_booking(app: App) -> None:
    pid = make(app)
    before = len(app.journal(pid))
    key = expectations(app, pid)[0]["key"]
    r = app.client.post(f"/api/portfolios/{pid}/savings-expectations/fail", params={"key": key})
    assert r.status_code == 201, r.text
    assert [e["status"] for e in expectations(app, pid)] == ["failed", "expected"]
    assert len(app.journal(pid)) == before
    assert holdings(app, pid) == {"AAA": D("10")}
    again = app.client.post(f"/api/portfolios/{pid}/savings-expectations/fail", params={"key": key})
    assert again.status_code == 422
    assert [e["key"] for e in expectations(app, pid, "expected")] == [
        expectations(app, pid)[1]["key"]
    ]


def test_auto_confirm_books_at_the_close_like_a_simulation(app: App) -> None:
    pid = make(app, auto_confirm_savings=True)
    assert app.client.get(f"/api/portfolios/{pid}").json()["auto_confirm_savings"] is True
    assert expectations(app, pid) == []
    events = app.ledger.events(pid)
    deposits = [e for e in events if isinstance(e, Deposit)]
    buys = [e for e in events if isinstance(e, Buy)]
    assert [e.amount.amount for e in deposits] == [D("100.00"), D("100.00")]
    # simulated purchase at the close of 10.00, source "sim" (an estimate)
    assert [(e.instrument_id, e.price, e.source) for e in buys] == [("BBB", D("10.00"), "sim")] * 2
    assert holdings(app, pid)["BBB"] > 0


def test_a_simulation_replays_unchanged(app: App) -> None:
    pid = make(app, "Sim", opening=False)
    assert app.client.get(f"/api/portfolios/{pid}").json()["kind"] == "simulation"
    assert expectations(app, pid) == []
    buys = [e for e in app.ledger.events(pid) if isinstance(e, Buy) and e.instrument_id == "BBB"]
    assert len(buys) == 2
    assert all(e.causation_id and e.causation_id.startswith("savings:1:") for e in buys)
    # switching a depot to simulation or back changes nothing already booked
    patched = app.client.patch(f"/api/portfolios/{pid}", json={"auto_confirm_savings": True})
    assert patched.status_code == 200


def test_open_expectations_show_in_the_summary_and_overdue_ones_in_the_warnings(app: App) -> None:
    pid = make(app)
    sim = Simulator(app.ledger, app.store, app.engine)
    s = depot_summary(app.engine, app.store, sim, pid)
    assert [(x.due, x.amount, x.name) for x in s.expected_savings] == [
        (date(2021, 3, 1), D("100.00"), "Synthetic BBB"),
        (D4, D("100.00"), "Synthetic BBB"),
    ]  # fmt: skip
    text = notif.render_depot(s, "de")
    assert "Erwartet, noch nicht bestätigt: Sparplan Synthetic BBB, 100,00 € vom 01.03.2021" in text
    assert "Expected, not yet confirmed: savings plan Synthetic BBB" in notif.render_depot(s, "en")
    # 2021-03-01 is a Monday: 5 trading days later (03-08) it is not yet overdue, a day after it is
    assert exps.overdue(app.engine, pid, date(2021, 3, 8)) == []
    late = exps.overdue(app.engine, pid, date(2021, 3, 9))
    assert [e.due for e in late] == [date(2021, 3, 1)]
    w = notif.depot_warnings(app.engine, app.store.data_dir, pid, date(2021, 4, 9), 3)
    assert [e.due for e in w.overdue] == [date(2021, 3, 1), D4]
    assert bool(w)
    de = notif.render_warnings(w, "de")
    assert "Sparplan Synthetic BBB vom 01.03.2021 (100,00 €) ist noch nicht bestätigt" in de
    # once confirmed or failed, the warning goes
    keys = [e["key"] for e in expectations(app, pid)]
    assert confirm(app, pid, keys[0], price="10", quantity="10").status_code == 201
    app.client.post(f"/api/portfolios/{pid}/savings-expectations/fail", params={"key": keys[1]})
    w = notif.depot_warnings(app.engine, app.store.data_dir, pid, date(2021, 4, 9), 3)
    assert w.overdue == []


def test_delete_removes_the_expectations(app: App) -> None:
    pid = make(app)
    assert app.client.delete(f"/api/portfolios/{pid}").status_code == 200
    assert exps.keys(app.engine, pid) == set()
