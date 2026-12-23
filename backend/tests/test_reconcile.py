"""Reconciliation of a real depot with the broker's depot statement (#380).

Depot "Echt" as in test_real_booking: 10 AAA at 20.00 (cost 200.00) from 2021-03-01; closes
AAA 30 / 30 / 30 / 40 and BBB 10 on 2021-03-01 / 02 / 03 / 04-01.
"""

import asyncio
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.core.events import PositionCorrection
from foliosimlab.core.ledger import LedgerState
from test_real_booking import D1, D3, App

FIX = Path(__file__).parent / "fixtures" / "reconcile"
AAA, BBB = "DE000SYNTH01", "DE000SYNTH02"


@pytest.fixture
def app(tmp_path: Path) -> App:
    return App(tmp_path)


def post(app: App, pid: str, path: str, status: int = 200, **body: Any) -> dict[str, Any]:
    r = app.client.post(f"/api/portfolios/{pid}/reconcile{path}", json=body)
    assert r.status_code == status, r.text
    return dict(r.json())


def lots(app: App, pid: str) -> list[tuple[str, D, D]]:
    return [(x.instrument_id, x.quantity, x.cost) for x in app.ledger.state(pid).lots]


def assert_replays(app: App, pid: str) -> None:
    state = app.ledger.state(pid)
    assert app.ledger.rebuild(pid).to_dict() == state.to_dict()
    events = app.ledger.events(pid, raw=True)
    assert LedgerState.replay(pid, events, False).to_dict() == state.to_dict()


def test_a_matching_statement_has_no_difference(app: App) -> None:
    pid = app.create()
    out = post(app, pid, "", csv=f"isin,quantity,avg_cost\n{AAA},10,20.00\n")
    assert (out["differences"], out["matching"], out["as_of"]) == ([], 1, "2021-04-01")
    assert out["matches"][0]["isin"] == AAA
    # a half-cent rounding of the shown average is no difference: 10 x 20.0004 = 200.004 -> 200.00
    out = post(app, pid, "", csv=f"isin,quantity,avg_cost\n{AAA},10,20.0004\n")
    assert out["differences"] == []


def test_ing_statement_quantity_cost_and_missing_position_are_booked(app: App) -> None:
    pid = app.create()
    cash = app.cash(pid)
    content = (FIX / "ing_depotuebersicht.csv").read_text(encoding="utf-8")
    out = post(app, pid, "", csv=content)
    assert (out["format"], out["as_of"], out["matching"]) == (
        "ing-depotuebersicht",
        "2021-04-01",
        0,
    )
    by = {d["isin"]: d for d in out["differences"]}
    # AAA: 12.5 x 19.20 = 240.00 at the broker, 10 units / 200.00 here
    a = by[AAA]
    assert (a["status"], a["quantity_delta"], a["cost_delta"]) == ("quantity_cost", "2.5", "40.00")
    assert (a["app_avg_cost"], a["broker_avg_cost"]) == ("20.0000", "19.2000")
    # BBB: 1000 x 10.50 = 10500.00 at the broker, none here
    assert (by[BBB]["status"], by[BBB]["broker_cost"]) == ("missing_in_app", "10500.00")
    assert "Synthetic BBB" in by[BBB]["text"]
    assert lots(app, pid) == [("AAA", D(10), D("200.00"))]  # the diff books nothing

    done = post(app, pid, "/book", 201, csv=content)
    assert done["differences"] == [] and done["matching"] == 2 and len(done["booked"]) == 2
    assert lots(app, pid) == [
        ("AAA", D(10), D("200.00")),
        ("AAA", D("2.5"), D("40.00")),
        ("BBB", D(1000), D("10500.00")),
    ]
    assert app.cash(pid) == cash  # a correction moves no money
    assert app.ledger.state(pid).realised == []
    assert_replays(app, pid)
    # a second import of the same file shows nothing left, and nothing more to book
    assert post(app, pid, "", csv=content)["differences"] == []
    post(app, pid, "/book", 422, csv=content)
    # the stored valuation of the day follows: 12.5 x 40 + 1000 x 10 = 10 500.00
    assert app.snapshots(pid)["2021-04-01"][1] == 1_050_000
    journal = [r for r in app.journal(pid) if r["type"] == "PositionCorrection"]
    assert [(r["origin"], r["payload"]["instrument_id"]) for r in journal] == [
        ("real", "AAA"), ("real", "BBB"),
    ]  # fmt: skip


def test_extra_position_and_cost_only_difference(app: App) -> None:
    pid = app.create()
    # broker: only BBB (5 x 10.00); here AAA is held and BBB is not
    out = post(app, pid, "", csv=f"isin,quantity,avg_cost\n{BBB},5,10.00\n")
    by = {d["isin"]: d["status"] for d in out["differences"]}
    assert by == {AAA: "extra_in_app", BBB: "missing_in_app"}
    post(app, pid, "/book", 201, csv=f"isin,quantity,avg_cost\n{BBB},5,10.00\n")
    assert lots(app, pid) == [("BBB", D(5), D("50.00"))]
    assert app.ledger.state(pid).realised == []  # not a sale: no tax
    assert_replays(app, pid)


def test_cost_correction_changes_the_tax_of_a_later_sale(app: App) -> None:
    pid = app.create()
    csv = f"isin,quantity,avg_cost\n{AAA},10,21.50\n"
    out = post(app, pid, "", csv=csv, as_of="2021-03-02")
    assert (out["differences"][0]["status"], out["differences"][0]["cost_delta"]) == (
        "cost",
        "15.00",
    )
    post(app, pid, "/book", 201, csv=csv, as_of="2021-03-02")
    assert lots(app, pid) == [("AAA", D(10), D("215.00"))]
    # a sale of the 10 on 2021-03-03 at 35.00: 350.00 - 215.00 = gain 135.00
    # KapESt 25 % = 33.75, Soli 5.5 % of it = 1.85625 -> 1.86; cash 350.00 - 33.75 - 1.86
    app.book(
        pid, kind="sell", day=D3.isoformat(), instrument_id="AAA", quantity="10", price="35.00"
    )
    assert app.cash(pid) == D("314.39")
    assert_replays(app, pid)


def test_only_the_chosen_positions_are_booked_all_or_nothing(app: App) -> None:
    pid = app.create()
    csv = f"isin,quantity,avg_cost\n{AAA},11,20.00\n{BBB},5,10.00\n"
    out = post(app, pid, "/book", 201, csv=csv, isins=[BBB])
    assert [d["isin"] for d in out["differences"]] == [AAA]
    assert lots(app, pid) == [("AAA", D(10), D("200.00")), ("BBB", D(5), D("50.00"))]
    # an ISIN without a difference is refused and nothing of the rest is booked
    n = len(app.journal(pid))
    r = app.client.post(
        f"/api/portfolios/{pid}/reconcile/book", json={"csv": csv, "isins": [AAA, "XX0000000000"]}
    )
    assert (r.status_code, r.json()["detail"]) == (422, "reconcile.no_difference:XX0000000000")
    assert len(app.journal(pid)) == n


def test_unreadable_file_is_refused_with_line_and_reason(app: App) -> None:
    pid = app.create()
    n = len(app.journal(pid))
    bad = f"isin,quantity,avg_cost\n{AAA},10,20.00\n{BBB},zehn,10.00\n"
    for path in ("", "/book"):
        r = app.client.post(f"/api/portfolios/{pid}/reconcile{path}", json={"csv": bad})
        assert (r.status_code, r.json()["detail"]) == (
            422, "reconcile.import_invalid:3:quantity_format",
        )  # fmt: skip
    r = app.client.post(f"/api/portfolios/{pid}/reconcile", json={"csv": "foo;bar\n1;2\n"})
    assert r.json()["detail"] == "reconcile.import_invalid:1:format_unknown"
    assert len(app.journal(pid)) == n


def test_refusals(app: App) -> None:
    pid = app.create()
    csv = f"isin,quantity,avg_cost\n{AAA},11,20.00\n"
    r = app.client.post(
        f"/api/portfolios/{pid}/reconcile", json={"csv": csv, "as_of": "2021-05-01"}
    )
    assert (r.status_code, r.json()["detail"]) == (422, "real.after_last_day:2021-04-01")
    r = app.client.post(
        f"/api/portfolios/{pid}/reconcile", json={"csv": csv, "as_of": "2021-02-01"}
    )
    assert r.json()["detail"] == "real.before_start:2021-03-01"
    # an ISIN that is not in the instrument list is shown, never booked
    out = post(app, pid, "", csv="isin,quantity,avg_cost\nDE000UNKNOWN9,1,1.00\n")
    unknown = next(d for d in out["differences"] if d["isin"] == "DE000UNKNOWN9")
    assert (unknown["status"], unknown["bookable"]) == ("unknown_isin", False)
    r = app.client.post(
        f"/api/portfolios/{pid}/reconcile/book", json={"csv": csv + "DE000UNKNOWN9,1,1.00\n",
                                                        "isins": ["DE000UNKNOWN9"]})  # fmt: skip
    assert r.json()["detail"] == "reconcile.not_bookable:DE000UNKNOWN9"
    sim = app.create("Sim2")
    app.client.patch(f"/api/portfolios/{sim}", json={"kind": "simulation"})
    r = app.client.post(f"/api/portfolios/{sim}/reconcile", json={"csv": csv})
    assert (r.status_code, r.json()["detail"]) == (409, "real.not_a_real_depot")


def test_a_fund_correction_in_a_closed_year_is_not_modelled(app: App) -> None:
    app.bars("FFF", {D1: "100", date(2022, 1, 3): "110"})
    pid = app.create(instruments=["FFF"])
    app.bars("AAA", {date(2022, 1, 3): "40"})
    app.run(pid)
    r = app.client.post(
        f"/api/portfolios/{pid}/reconcile/book",
        json={"csv": "isin,quantity,avg_cost\nIE000SYNTH03,1,10.00\n", "as_of": "2021-04-01"},
    )
    assert (r.status_code, r.json()["detail"]) == (
        422, "real.backdated_fund_closed_year:FFF",
    )  # fmt: skip


def test_the_position_correction_replays_and_is_labelled() -> None:
    from foliosimlab.decisions.explain import EVENTS

    assert EVENTS["PositionCorrection"] == "Bestandskorrektur"
    assert PositionCorrection.__name__ in EVENTS


def test_mcp_tool_reconciles_and_books(app: App) -> None:
    from foliosimlab.mcp.server import make_mcp

    pid = app.create()
    server = make_mcp(app.app)
    csv = f"isin,quantity,avg_cost\n{AAA},11,20.00\n"

    def call(args: dict[str, Any]) -> Any:
        out = asyncio.run(server.call_tool("reconcile_depot", {"portfolio_id": pid, **args}))
        assert not getattr(out, "isError", False), out
        return out

    call({"statement": csv})
    assert lots(app, pid) == [("AAA", D(10), D("200.00"))]
    call({"statement": csv, "book": "all"})
    assert lots(app, pid) == [("AAA", D(10), D("200.00")), ("AAA", D(1), D("20.00"))]
    bad = asyncio.run(server.call_tool("reconcile_depot",
                                       {"portfolio_id": pid, "statement": "x;y\n"}))  # fmt: skip
    assert getattr(bad, "isError", False)
