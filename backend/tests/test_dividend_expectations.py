"""Dividends of a real depot are expected, never reinvested (#401); expected values are
hand-computed in the comments.

Depot "Echt": 6 AAA taken over at 20.00, closes 30.00, dividend 1.00 per share on the ex-dates,
freistellungsauftrag share 0, so every dividend is taxed: on 6.00 gross KapESt 25 % = 1.50,
Soli 5.5 % of it = 0.0825 -> 0.08 (§ 43a, § 32d Abs. 1 EStG; SolZG § 4), net 4.42.
"""

import time
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.app import notifications as notif
from foliosimlab.core.events import Buy, Deposit, DividendPaid, Reversal, TaxPaid, Vorabpauschale
from foliosimlab.data.ports import CorporateAction, CorporateActionKind
from test_real_booking import NOW, App

START = date(2021, 3, 1)
EX = [date(2021, 6, 1), date(2021, 9, 1), date(2021, 12, 1), date(2022, 3, 1)]
OPENING = [{"isin": "DE000SYNTH01", "quantity": "6", "avg_cost": "20"}]


@pytest.fixture
def app(tmp_path: Path) -> App:
    return App(tmp_path)


def dividends(app: App, iid: str, days: list[date], value: str = "1.00") -> None:
    app.store.write_actions(
        [CorporateAction(iid, d, CorporateActionKind.DIVIDEND, D(value), "t", f"t:{iid}{d}")
         for d in days], NOW,
    )  # fmt: skip


def make(app: App, ex: list[date] = EX, kind: str | None = None, **config: Any) -> str:
    app.bars("AAA", {d: "30" for d in [START, *ex]})
    dividends(app, "AAA", ex)
    body = {
        "start_date": START.isoformat(), "start_capital": "0", "opening_positions": OPENING,
        "freistellungsauftrag_share": "0", **config,
    }  # fmt: skip
    r = app.client.post("/api/portfolios", json={"name": "Echt", "config": body})
    assert r.status_code == 201, r.text
    pid = str(r.json()["portfolio_id"])
    if kind:
        assert app.client.patch(f"/api/portfolios/{pid}", json={"kind": kind}).status_code == 200
    app.run(pid)
    return pid


def portfolio(app: App, pid: str) -> dict[str, Any]:
    return dict(app.client.get(f"/api/portfolios/{pid}").json())


def expected(app: App, pid: str) -> list[dict[str, Any]]:
    return list(portfolio(app, pid)["expected_dividends"])


def held(app: App, pid: str) -> dict[str, D]:
    return dict(app.ledger.state(pid).positions())


def booked(app: App, pid: str) -> list[DividendPaid]:
    return [e for e in app.ledger.events(pid) if isinstance(e, DividendPaid)]


def test_a_year_of_dividends_keeps_whole_quantities(app: App) -> None:
    pid = make(app)
    rows = expected(app, pid)
    assert [(e["due"], e["gross"], e["withholding"], e["net"]) for e in rows] == [
        (d.isoformat(), "6.00", "0.00", "4.42") for d in EX
    ]
    assert (rows[0]["kapest"], rows[0]["soli"], rows[0]["name"]) == (
        "1.50", "0.08", "Synthetic AAA",
    )  # fmt: skip
    assert held(app, pid) == {"AAA": D("6")}
    assert app.cash(pid) == D(0)
    assert not {e["type"] for e in app.journal(pid)} & {"DividendPaid", "Buy", "TaxPaid"}
    app.run(pid)  # a second run expects nothing twice
    assert len(expected(app, pid)) == 4


def test_confirmed_with_the_brokers_figures(app: App) -> None:
    pid = make(app, EX[:1])
    (row,) = expected(app, pid)
    body = {
        "kind": "dividend", "day": EX[0].isoformat(), "instrument_id": "AAA", "gross": "6.00",
        "kapest": "1.45", "soli": "0.07", "expectation_key": row["key"],
    }  # fmt: skip
    r = app.client.post(f"/api/portfolios/{pid}/real-bookings", json=body)
    assert r.status_code == 201, r.text
    # 6.00 - 1.45 - 0.07 = 4.48 arrives; the quantity stays
    assert app.cash(pid) == D("4.48")
    assert held(app, pid) == {"AAA": D("6")}
    assert expected(app, pid) == []
    (paid,) = booked(app, pid)
    assert paid.data_ref == row["key"]
    assert not any(e["unverified"] for e in app.journal(pid))
    app.run(pid)
    assert len(booked(app, pid)) == 1 and expected(app, pid) == []
    # closed: it cannot be confirmed twice
    again = app.client.post(f"/api/portfolios/{pid}/real-bookings", json=body)
    assert (again.status_code, again.json()["detail"]) == (422, "real.expectation_closed")
    # cancelling the dividend expects it again
    rev = app.client.post(f"/api/portfolios/{pid}/real-bookings/{paid.sequence}/reverse", json={})
    assert rev.status_code == 201, rev.text
    assert [e["key"] for e in expected(app, pid)] == [row["key"]]
    assert app.cash(pid) == D(0)


def test_a_dividend_entered_without_the_key_closes_the_expected_one(app: App) -> None:
    pid = make(app, EX[:2])
    app.book(pid, kind="dividend", day=EX[1].isoformat(), instrument_id="AAA", gross="6.00")
    assert [e["due"] for e in expected(app, pid)] == [EX[0].isoformat()]


def test_failed_dividend_books_nothing(app: App) -> None:
    pid = make(app, EX[:1])
    (row,) = expected(app, pid)
    url = f"/api/portfolios/{pid}/dividend-expectations/fail"
    assert app.client.post(url, params={"key": row["key"]}).status_code == 201
    assert expected(app, pid) == [] and booked(app, pid) == []
    again = app.client.post(url, params={"key": row["key"]})
    assert again.json()["detail"] == "real.expectation_closed"


def test_bulk_confirms_eighteen_executions_and_a_dividend_at_their_expected_values(
    app: App,
) -> None:
    days = [date(2021 + (2 + i) // 12, (2 + i) % 12 + 1, 1) for i in range(18)]
    app.bars("BBB", {d: "12.50" if d == days[5] else "10" for d in days})
    app.bars("AAA", {d: "30" for d in days})
    dividends(app, "AAA", [days[3]])
    plan = {"instrument_id": "BBB", "amount": "100.00", "day": 1, "start": "2021-03"}
    body = {
        "start_date": START.isoformat(), "start_capital": "0", "opening_positions": OPENING,
        "freistellungsauftrag_share": "0", "instruments": ["BBB"], "savings_plans": [plan],
    }  # fmt: skip
    r = app.client.post("/api/portfolios", json={"name": "Echt", "config": body})
    pid = str(r.json()["portfolio_id"])
    app.run(pid)
    out = portfolio(app, pid)
    assert (len(out["expected_savings"]), len(out["expected_dividends"])) == (18, 1)
    r = app.client.post(
        f"/api/portfolios/{pid}/open-items",
        json={
            "action": "confirm",
            "savings": [e["key"] for e in out["expected_savings"]],
            "dividends": [e["key"] for e in out["expected_dividends"]],
        },
    )
    assert r.status_code == 201, r.text
    assert r.json() == {"done": 19, "failed": []}
    # 17 instalments at 10.00 = 10 units each, one at 12.50 = 8: 178 units, paid in exactly;
    # the dividend leaves its net 4.42 in cash
    assert held(app, pid) == {"AAA": D("6"), "BBB": D("178")}
    assert app.cash(pid) == D("4.42")
    assert portfolio(app, pid)["expected_savings"] == []
    # valued once for the whole batch: the latest stored day is what the ledger holds
    cash, positions, total = app.snapshots(pid)[max(app.snapshots(pid))]
    assert (cash, total) == (442, cash + positions)
    journal = app.journal(pid)
    real = [e for e in journal if e["type"] in ("Deposit", "Buy", "DividendPaid")]
    assert len(real) == 18 + 18 + 1 and all(e["unverified"] for e in real)


def test_bulk_keeps_an_item_without_a_close_open_and_can_fail_the_rest(app: App) -> None:
    pid = make(app, EX[:2])
    keys = [e["key"] for e in expected(app, pid)]
    url = f"/api/portfolios/{pid}/open-items"
    r = app.client.post(url, json={"action": "fail", "dividends": [*keys, "nope"]})
    assert r.json() == {
        "done": 2,
        "failed": [{"kind": "dividend", "key": "nope", "error": "real.expectation_unknown"}],
    }
    assert expected(app, pid) == [] and booked(app, pid) == []


@pytest.mark.parametrize("mode", ["reinvest", "payout"])
def test_estimates_a_real_depot_booked_before_are_reversed(app: App, mode: str) -> None:
    # booked the old way (while a simulation), then marked as the real depot it is
    pid = make(app, EX[:2], kind="simulation", dividend_mode=mode)
    assert len(booked(app, pid)) == 2
    if mode == "reinvest":
        assert held(app, pid)["AAA"] > D("6")  # 4.42 bought a fraction of a share
    assert app.client.patch(f"/api/portfolios/{pid}", json={"kind": "real"}).status_code == 200
    app.run(pid)
    assert held(app, pid) == {"AAA": D("6")}
    assert app.cash(pid) == D(0)
    assert booked(app, pid) == []
    assert [(e["gross"], e["net"]) for e in expected(app, pid)] == [("6.00", "4.42")] * 2
    journal = app.journal(pid)
    paid = [e for e in journal if e["type"] == "DividendPaid"]
    assert len(paid) == 2 and all(e["reversed_by"] for e in paid)
    assert any(e["payload"].get("reason") == "dividend_now_expected" for e in journal)
    # the stored values of every day follow, and a second run changes nothing
    assert {v[0] for v in app.snapshots(pid).values()} == {0}
    before = app.ledger.events(pid, raw=True)
    app.run(pid)
    assert app.ledger.events(pid, raw=True) == before and len(expected(app, pid)) == 2


def test_server_start_reverses_them(tmp_path: Path) -> None:
    app = App(tmp_path)
    pid = make(app, EX[:1], kind="simulation")
    assert app.client.patch(f"/api/portfolios/{pid}", json={"kind": "real"}).status_code == 200
    again = App(tmp_path)
    assert held(again, pid) == {"AAA": D("6")}
    assert len(expected(again, pid)) == 1
    assert sum(isinstance(e, Reversal) for e in again.ledger.events(pid, raw=True)) >= 3


def test_a_simulation_reinvests_as_before(app: App) -> None:
    pid = make(app, EX[:1], kind="simulation")
    # net 4.42 reinvested at 30.00 less the 1.00 order fee: 3.42 / 30 = 0.114 units
    assert held(app, pid) == {"AAA": D("6.114000")}
    assert any(isinstance(e, Buy) for e in app.ledger.events(pid))
    assert expected(app, pid) == []


def test_hold_shadow_keeps_the_dividend_as_cash_like_the_depot(app: App) -> None:
    pid = make(app, EX[:2])
    r = app.client.post(
        f"/api/portfolios/{pid}/alternatives", json={"alternatives": [{"kind": "keep"}]}
    )
    assert r.status_code == 201, r.text
    sid = r.json()["shadows"][0]["shadow_id"]
    job = r.json()["shadows"][0]["job"]
    while job["state"] == "running":
        time.sleep(0.01)
        job = app.client.get(f"/api/jobs/{job['job_id']}").json()
    r = app.client.post(
        f"/api/portfolios/{pid}/open-items",
        json={"action": "confirm", "dividends": [e["key"] for e in expected(app, pid)]},
    )
    assert r.json()["done"] == 2
    app.run(sid)
    assert held(app, sid) == {"AAA": D("6")}
    assert app.cash(sid) == app.cash(pid) == D("8.84")
    assert app.snapshots(sid) == app.snapshots(pid)


def test_daily_message_and_depot_summary_name_the_expected_dividend(app: App) -> None:
    pid = make(app, EX[:1])
    s = app.client.get(f"/api/portfolios/{pid}/summary").json()
    assert [(e["gross"], e["withholding"], e["net"]) for e in s["expected_dividends"]] == [
        ("6.00", "0.00", "4.42")
    ]
    text = notif.preview(app.engine, app.app.state.data_dir, today=EX[0])["text"]
    assert (
        "Erwartet, noch nicht bestätigt: Dividende Synthetic AAA vom 01.06.2021: brutto 6,00 €, "
        "Quellensteuer 0,00 €, netto 4,42 €" in text
    )


def test_an_expected_distribution_reduces_the_vorabpauschale(tmp_path: Path) -> None:
    """§ 18 Abs. 1 InvStG: 100 fund units, 100.00 at the start of 2023, 130.00 at its end,
    Basiszins 2.55 %: Basisertrag 100 x 100 x 0.7 x 0.0255 = 178.50, below the rise of 3000;
    the distribution of 100 x 0.50 = 50.00 comes off it: Vorabpauschale 128.50."""
    app = App(tmp_path)
    app.bars("FFF", {date(2023, 1, 2): "100", date(2023, 6, 1): "100",
                     date(2023, 12, 29): "130", date(2024, 1, 2): "130"})  # fmt: skip
    dividends(app, "FFF", [date(2023, 6, 1)], "0.50")
    body = {
        "start_date": "2023-01-02", "start_capital": "0", "freistellungsauftrag_share": "0",
        "opening_positions": [{"isin": "IE000SYNTH03", "quantity": "100", "avg_cost": "90"}],
    }  # fmt: skip
    r = app.client.post("/api/portfolios", json={"name": "Echt", "config": body})
    assert r.status_code == 201, r.text
    pid = str(r.json()["portfolio_id"])
    app.run(pid)
    (vorab,) = [e for e in app.ledger.events(pid) if isinstance(e, Vorabpauschale)]
    assert vorab.amount.amount == D("128.50")
    # the broker's credit can still be booked into that year
    (row,) = expected(app, pid)
    r = app.client.post(
        f"/api/portfolios/{pid}/open-items", json={"action": "confirm", "dividends": [row["key"]]}
    )
    assert r.json() == {"done": 1, "failed": []}


FUND_EX, FUND_JAN = date(2024, 12, 16), date(2025, 1, 8)
BEFORE_TURN, AFTER_TURN = date(2024, 12, 30), FUND_JAN


def make_fund(app: App, start_capital: str = "0") -> str:
    """100 fund units, 100.00 at the start of 2024, 130.00 at its end and the start of 2025,
    160.00 at its end; distribution 100 x 1.00 with ex-date 2024-12-16."""
    app.bars("FFF", {date(2024, 1, 2): "100", FUND_EX: "130", BEFORE_TURN: "130",
                     date(2025, 1, 2): "130", FUND_JAN: "130", date(2025, 12, 30): "160",
                     date(2026, 1, 2): "160"})  # fmt: skip
    dividends(app, "FFF", [FUND_EX])
    body = {
        "start_date": "2024-01-02", "start_capital": start_capital,
        "freistellungsauftrag_share": "0",
        "opening_positions": [{"isin": "IE000SYNTH03", "quantity": "100", "avg_cost": "90"}],
    }  # fmt: skip
    r = app.client.post("/api/portfolios", json={"name": "Echt", "config": body})
    assert r.status_code == 201, r.text
    return str(r.json()["portfolio_id"])


def vorab(app: App, pid: str) -> list[tuple[int, D]]:
    return [
        (e.year, e.amount.amount) for e in app.ledger.events(pid) if isinstance(e, Vorabpauschale)
    ]


def confirm(app: App, pid: str, method: str, day: date) -> None:
    (row,) = expected(app, pid)
    if method == "bulk" and day == FUND_EX:  # bulk books on the ex-date only
        r = app.client.post(
            f"/api/portfolios/{pid}/open-items",
            json={"action": "confirm", "dividends": [row["key"]]},
        )
        assert r.json() == {"done": 1, "failed": []}, r.text
        return
    key = {} if method == "no_key" else {"expectation_key": row["key"]}
    app.book(pid, kind="dividend", day=day.isoformat(), instrument_id="FFF", gross="100.00", **key)


def cancel(app: App, pid: str) -> None:
    (paid,) = booked(app, pid)
    r = app.client.post(f"/api/portfolios/{pid}/real-bookings/{paid.sequence}/reverse", json={})
    assert r.status_code == 201, r.text
    assert len(expected(app, pid)) == 1


# (first booking's date, booked after the year turn, cancelled after it, entered again after it,
# date entered again). Left out as they cannot occur: a January date before the year turn, a
# cancellation before a booking made after it, and a bulk confirmation dated in January.
CASES = [
    (first, late, gone, again_late, again)
    for first in (FUND_EX, FUND_JAN)
    for late in (False, True)
    for gone in (False, True)
    for again_late in (False, True)
    for again in (FUND_EX, FUND_JAN)
    if (late or first == FUND_EX)
    and (gone or not late)
    and (again_late or not gone)
    and (again_late or again == FUND_EX)
]


@pytest.mark.parametrize("method", ["bulk", "key", "no_key"])
@pytest.mark.parametrize(("first", "late", "gone", "again_late", "again"), CASES)
def test_a_distribution_is_deducted_once_however_it_is_corrected(
    tmp_path: Path, method: str, first: date, late: bool, gone: bool, again_late: bool,
    again: date,
) -> None:  # fmt: skip
    """§ 18 Abs. 1 InvStG, data of :func:`make_fund`.
    2024: 100 x 100 x 0.7 x 0.0229 = 160.30, less the 100.00 distributed = 60.30.
    2025: 100 x 130 x 0.7 x 0.0253 = 230.23; nothing was distributed for 2025."""
    if method == "bulk" and first == FUND_JAN:
        pytest.skip("a bulk confirmation is dated on the ex-date")
    app = App(tmp_path)
    pid = make_fund(app)

    def turn_if(after: bool) -> None:
        if after:
            app.run(pid, AFTER_TURN)

    app.run(pid, BEFORE_TURN)
    turn_if(late)
    confirm(app, pid, method, first)
    turn_if(gone)
    cancel(app, pid)
    turn_if(again_late)
    confirm(app, pid, method, again)
    app.run(pid, AFTER_TURN)
    cancel(app, pid)  # once more, on the other date
    confirm(app, pid, method, FUND_JAN if again == FUND_EX else FUND_EX)
    app.run(pid)
    assert vorab(app, pid) == [(2024, D("60.30")), (2025, D("230.23"))]
    (paid,) = booked(app, pid)
    assert paid.vorab_year == (2024 if paid.event_time.year == 2025 else None)
    assert expected(app, pid) == [] and app.cash(pid) > D(0)
    if paid.vorab_year:
        assert any(e["payload"].get("vorab_year") == 2024 for e in app.journal(pid))


def taxes(app: App, pid: str) -> list[tuple[date, str, D]]:
    return sorted(
        (e.event_time.date(), e.kind, e.amount.amount)
        for e in app.ledger.events(pid) if isinstance(e, TaxPaid)
    )  # fmt: skip


def paid_in(app: App, pid: str) -> list[tuple[date, D]]:
    """Deposits other than the start capital."""
    return [
        (e.event_time.date(), e.amount.amount)
        for e in app.ledger.events(pid)
        if isinstance(e, Deposit) and e.event_time.date() > date(2024, 1, 2)
    ]


# KapESt 25 % and Soli 5.5 % of it (§ 32d Abs. 1 EStG, SolZG § 4) on the 70 % of an equity fund's
# income that § 20 Abs. 1 InvStG leaves taxable:
# Vorabpauschale 2024, 60.30 -> 42.21: 10.55 + 0.58 = 11.13, booked 2025-01-02 (§ 18 Abs. 3);
# distribution, 100.00 -> 70.00: 17.50 + 0.96 = 18.46;
# Vorabpauschale 2025, 230.23 -> 161.16: 40.29 + 2.22 = 42.51, booked 2026-01-02.
def tax_rows(day: date, *, both_years: bool) -> list[tuple[date, str, D]]:
    rows = [
        (date(2025, 1, 2), "kapest", D("10.55")), (date(2025, 1, 2), "soli", D("0.58")),
        (day, "kapest", D("17.50")), (day, "soli", D("0.96")),
    ]  # fmt: skip
    if both_years:
        rows += [(date(2026, 1, 2), "kapest", D("40.29")), (date(2026, 1, 2), "soli", D("2.22"))]
    return sorted(rows)


@pytest.mark.parametrize("method", ["bulk", "key", "no_key"])
def test_confirming_after_the_year_turn_keeps_the_booked_tax(tmp_path: Path, method: str) -> None:
    """1000.00 + 100.00 - 11.13 - 18.46 = 1070.41 (#412)."""
    app = App(tmp_path)
    pid = make_fund(app, "1000")
    app.run(pid, AFTER_TURN)
    confirm(app, pid, method, FUND_EX)
    assert taxes(app, pid) == tax_rows(FUND_EX, both_years=False)
    assert app.cash(pid) == D("1070.41") and paid_in(app, pid) == []


@pytest.mark.parametrize("again", [FUND_EX, FUND_JAN])
def test_correcting_after_both_year_turns_keeps_the_booked_tax(tmp_path: Path, again: date) -> None:
    """1070.41 - 42.51 = 1027.90, whichever date it is entered again on (#412)."""
    app = App(tmp_path)
    pid = make_fund(app, "1000")
    app.run(pid, BEFORE_TURN)
    confirm(app, pid, "key", FUND_EX)
    app.run(pid)
    assert app.cash(pid) == D("1027.90")
    cancel(app, pid)
    # Without the distribution: 1000.00 - 11.13 - 42.51.
    assert app.cash(pid) == D("946.36") and paid_in(app, pid) == []
    confirm(app, pid, "key", again)
    assert taxes(app, pid) == tax_rows(again, both_years=True)
    assert app.cash(pid) == D("1027.90") and paid_in(app, pid) == []


def test_a_fee_dated_before_the_year_turn_keeps_the_booked_tax(tmp_path: Path) -> None:
    """#412: 1000.00 - 1.00 - 11.13 = 987.87."""
    app = App(tmp_path)
    pid = make_fund(app, "1000")
    app.run(pid, AFTER_TURN)
    app.book(pid, kind="fee", day="2024-12-30", amount="1.00")
    assert app.cash(pid) == D("987.87")
    assert [t[2] for t in taxes(app, pid)] == [D("10.55"), D("0.58")]


def test_a_cancellation_without_spare_cash_pays_the_tax_in(tmp_path: Path) -> None:
    """§ 44 Abs. 1 Satz 7, Abs. 1b EStG: the booked tax stays and the missing cash is paid in,
    until a booking provides it again. 100.00 - 18.46 - 11.13 - 42.51 = 27.90."""
    app = App(tmp_path)
    pid = make_fund(app)
    app.run(pid, BEFORE_TURN)
    confirm(app, pid, "key", FUND_EX)
    app.run(pid)
    assert app.cash(pid) == D("27.90") and paid_in(app, pid) == []
    for _ in range(2):
        cancel(app, pid)
        assert paid_in(app, pid) == [(date(2025, 1, 2), D("11.13")), (date(2026, 1, 2), D("42.51"))]
        assert app.cash(pid) == D(0)
        assert [t[2] for t in taxes(app, pid)] == [D("10.55"), D("0.58"), D("40.29"), D("2.22")]
        confirm(app, pid, "key", FUND_EX)
        assert taxes(app, pid) == tax_rows(FUND_EX, both_years=True)
        assert app.cash(pid) == D("27.90") and paid_in(app, pid) == []


def test_entered_again_in_the_new_year_the_payment_for_the_old_tax_stays(tmp_path: Path) -> None:
    """Nothing but the payment covers the tax of 2025-01-02 when the money arrives on 01-08:
    100.00 - 18.46 = 81.54, less 42.51 a year later = 39.03."""
    app = App(tmp_path)
    pid = make_fund(app)
    app.run(pid, BEFORE_TURN)
    confirm(app, pid, "key", FUND_EX)
    app.run(pid, AFTER_TURN)
    cancel(app, pid)
    assert paid_in(app, pid) == [(date(2025, 1, 2), D("11.13"))]
    confirm(app, pid, "key", FUND_JAN)
    assert paid_in(app, pid) == [(date(2025, 1, 2), D("11.13"))]
    assert app.cash(pid) == D("81.54")
    app.run(pid)
    assert app.cash(pid) == D("39.03")


def test_a_withdrawal_is_refused_although_a_payment_was_booked_for_an_old_tax(app: App) -> None:
    pid = make_fund(app)
    app.run(pid, AFTER_TURN)
    confirm(app, pid, "key", FUND_EX)  # cash 100.00 - 18.46 = 81.54 beside the year turn's payment
    cancel(app, pid)
    app.refuse(pid, 422, "real.cash_negative", kind="withdrawal", day="2025-01-08", amount="1.00")


@pytest.mark.parametrize(("after_turn", "vorab_2024"), [(False, "160.30"), (True, "60.30")])
def test_a_failed_distribution_and_the_vorabpauschale(
    tmp_path: Path, after_turn: bool, vorab_2024: str
) -> None:
    """Marked failed before the year turn: nothing was distributed, 160.30 for 2024. Marked
    failed after it: the booked Vorabpauschale stays 60.30, as closed years are not assessed
    again (a stated limitation)."""
    app = App(tmp_path)
    pid = make_fund(app)
    app.run(pid, AFTER_TURN if after_turn else BEFORE_TURN)
    (row,) = expected(app, pid)
    url = f"/api/portfolios/{pid}/dividend-expectations/fail"
    assert app.client.post(url, params={"key": row["key"]}).status_code == 201
    app.run(pid)
    assert vorab(app, pid) == [(2024, D(vorab_2024)), (2025, D("230.23"))]


def test_an_upgraded_depot_can_confirm_a_fund_distribution_of_a_closed_year(tmp_path: Path) -> None:
    """2021 has a negative Basiszins (§ 18 Abs. 1 InvStG): no Vorabpauschale is booked, so the
    reversed distribution has nothing left to reduce and is booked into 2021."""
    app = App(tmp_path)
    app.bars("FFF", {date(2021, 3, 1): "100", date(2021, 6, 1): "100", date(2022, 3, 1): "100"})
    dividends(app, "FFF", [date(2021, 6, 1)], "0.50")
    body = {
        "start_date": "2021-03-01", "start_capital": "0", "freistellungsauftrag_share": "0",
        "opening_positions": [{"isin": "IE000SYNTH03", "quantity": "100", "avg_cost": "90"}],
    }  # fmt: skip
    r = app.client.post("/api/portfolios", json={"name": "Echt", "config": body})
    pid = str(r.json()["portfolio_id"])
    assert app.client.patch(f"/api/portfolios/{pid}", json={"kind": "simulation"}).is_success
    app.run(pid)
    assert len(booked(app, pid)) == 1
    assert app.client.patch(f"/api/portfolios/{pid}", json={"kind": "real"}).is_success
    app.run(pid)
    (row,) = expected(app, pid)
    r = app.client.post(
        f"/api/portfolios/{pid}/open-items", json={"action": "confirm", "dividends": [row["key"]]}
    )
    assert r.json() == {"done": 1, "failed": []}


def test_confirmed_instalments_resize_the_expected_dividend(app: App) -> None:
    """6 AAA held, six instalments of 100.00 at 10.00 = 60 units, ex-date after them: 66 units
    x 1.00 = 66.00; KapESt 25 % = 16.50, Soli 5.5 % of it = 0.9075 -> 0.91, net 48.59."""
    days = [date(2021, m, 1) for m in range(3, 9)]
    ex = date(2021, 9, 1)
    app.bars("AAA", {d: "10" for d in [*days, ex]})
    dividends(app, "AAA", [ex])
    plan = {"instrument_id": "AAA", "amount": "100.00", "day": 1, "start": "2021-03",
            "end": "2021-08"}  # fmt: skip
    body = {
        "start_date": START.isoformat(), "start_capital": "0", "opening_positions": OPENING,
        "freistellungsauftrag_share": "0", "savings_plans": [plan],
    }  # fmt: skip
    r = app.client.post("/api/portfolios", json={"name": "Echt", "config": body})
    assert r.status_code == 201, r.text
    pid = str(r.json()["portfolio_id"])
    app.run(pid)
    out = portfolio(app, pid)
    assert [e["gross"] for e in out["expected_dividends"]] == ["6.00"]
    savings = [e["key"] for e in out["expected_savings"]]
    assert len(savings) == 6
    url = f"/api/portfolios/{pid}/open-items"
    assert app.client.post(url, json={"action": "confirm", "savings": savings}).json()["done"] == 6
    (row,) = expected(app, pid)
    assert (row["gross"], row["net"]) == ("66.00", "48.59")
    r = app.client.post(url, json={"action": "confirm", "dividends": [row["key"]]})
    assert r.json() == {"done": 1, "failed": []}
    assert booked(app, pid)[0].gross.amount == D("66.00")
    assert app.cash(pid) == D("48.59")


def test_a_cancelled_dividend_is_sized_on_the_units_held_now(app: App) -> None:
    """As above, but the dividend is confirmed first and cancelled after the six instalments:
    66 units x 1.00 = 66.00, KapESt 16.50, Soli 0.91, net 48.59."""
    days = [date(2021, m, 1) for m in range(3, 9)]
    ex = date(2021, 9, 1)
    app.bars("AAA", {d: "10" for d in [*days, ex]})
    dividends(app, "AAA", [ex])
    plan = {"instrument_id": "AAA", "amount": "100.00", "day": 1, "start": "2021-03",
            "end": "2021-08"}  # fmt: skip
    body = {
        "start_date": START.isoformat(), "start_capital": "0", "opening_positions": OPENING,
        "freistellungsauftrag_share": "0", "savings_plans": [plan],
    }  # fmt: skip
    r = app.client.post("/api/portfolios", json={"name": "Echt", "config": body})
    pid = str(r.json()["portfolio_id"])
    app.run(pid)
    out = portfolio(app, pid)
    url = f"/api/portfolios/{pid}/open-items"
    keys = [e["key"] for e in out["expected_dividends"]]
    assert app.client.post(url, json={"action": "confirm", "dividends": keys}).json()["done"] == 1
    savings = [e["key"] for e in out["expected_savings"]]
    assert app.client.post(url, json={"action": "confirm", "savings": savings}).json()["done"] == 6
    cancel(app, pid)
    (row,) = expected(app, pid)
    assert (row["gross"], row["net"]) == ("66.00", "48.59")
