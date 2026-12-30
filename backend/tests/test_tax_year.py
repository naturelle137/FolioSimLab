"""The yearly tax report of a real depot (#405). Golden figures are computed by hand.

Depot "Echt", all positions acquired 2024-06-03: 10 US stock and 10 CH stock at 20.00, 100 units
of an equity fund at 40.00; Freistellungsauftrag share 1 (1000.00 EUR), no church tax.

Vorabpauschale for 2025, received January 2026 (§ 18 Abs. 3 InvStG), Basiszins 2.53 %: fund
100.00 -> 110.00: Basisertrag 100 x 100 x 0.7 x 0.0253 = 177.10, below the gain of 1000.00;
30 % free -> 123.97.

2026:
* US dividend 100.00, withholding 15.00 (treaty 15 %): creditable 15.00
* CH dividend 200.00, withholding 70.00 (35 %): creditable 15 % = 30.00, reclaimable 40.00
* sale of 10 US at 150.00, fee 1.00: 1500 - 1 - 200 = +1299.00 (stock pot)
* sale of 5 CH at 10.00: 50 - 100 = -50.00 (stock pot)
* sale of 10 fund units at 120.00: 1200 - 400 = 800.00, less the Vorabpauschale already taxed on
  them 17.71 (§ 19 Abs. 1 InvStG) = 782.29; 30 % free -> 547.60

Other pot: 300.00 dividends + 547.60 fund + 123.97 Vorabpauschale = 971.57; with the stock net of
1249.00: 2220.57, allowance 1000.00, taxable 1220.57. § 32d Abs. 1: 25 % = 305.14, less the
credit of 45.00 -> KapESt 260.14, Soli 5.5 % = 14.31.

Outlook: Vorabpauschale for 2026 on the 90 units left, Basiszins 3.20 %: 90 x 110 x 0.7 x 0.032 =
221.76, part of the report of 2027.
"""

import csv
import io
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.api import portfolios as api
from foliosimlab.app import notifications, tax_year, tax_year_text
from foliosimlab.app import portfolio_admin as admin
from foliosimlab.core.events import TaxPaid
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import FundTaxType
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.sim.engine import Simulator
from test_real_booking import App as Base
from test_vorabpauschale_forecast import Telegram

TODAY = date(2027, 1, 10)
ACQUIRED = "2024-06-03"
START = date(2025, 1, 2)
DEC15 = date(2026, 12, 15)


class App(Base):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        master = InstrumentMaster(self.engine)
        for iid, isin, country in (("US", "US000SYNTH21", "US"), ("CH", "CH000SYNTH22", "CH")):
            master.upsert(
                Instrument(iid, iid, "EUR", DataType.EQUITY, isin, dividend_country=country)
            )  # fmt: skip
        master.upsert(
            Instrument("EQ", "Synthetic EQ", "EUR", DataType.ETF, "IE000SYNTH23",
                       FundTaxType.EQUITY_FUND)
        )  # fmt: skip
        days = (START, date(2025, 12, 30), date(2026, 1, 2), date(2026, 3, 2), DEC15,
                date(2026, 12, 30), date(2027, 1, 4))  # fmt: skip
        self.bars("US", dict.fromkeys(days, "20"))
        self.bars("CH", dict.fromkeys(days, "20"))
        self.bars("EQ", dict(zip(days, ["100", "110", "110", "110", "110", "120", "120"],
                                 strict=True)))  # fmt: skip

    def depot(self, start: date = START, funds: bool = True) -> str:
        positions = [("US000SYNTH21", "10", "20"), ("CH000SYNTH22", "10", "20")]
        positions += [("IE000SYNTH23", "100", "40")] if funds else []
        body = {
            "start_date": start.isoformat(),
            "start_capital": "0",
            "freistellungsauftrag_share": "1",
            "opening_positions": [
                {"isin": i, "quantity": q, "avg_cost": c, "acquired": ACQUIRED}
                for i, q, c in positions
            ],
        }
        r = self.client.post("/api/portfolios", json={"name": "Echt", "config": body})
        assert r.status_code == 201, r.text
        pid = str(r.json()["portfolio_id"])
        self.run(pid, start)
        return pid

    def dividend(self, pid: str, day: date, iid: str, gross: str, withholding: str) -> None:
        self.book(pid, kind="dividend", day=day.isoformat(), instrument_id=iid, gross=gross,
                  withholding=withholding)  # fmt: skip

    def sell(self, pid: str, day: date, iid: str, qty: str, price: str, **extra: str) -> None:
        self.book(pid, kind="sell", day=day.isoformat(), instrument_id=iid, quantity=qty,
                  price=price, **extra)  # fmt: skip

    def full_year(self) -> str:
        pid = self.depot()
        self.run(pid, date(2026, 12, 30))
        day = date(2026, 3, 2)
        self.dividend(pid, day, "US", "100.00", "15.00")
        self.dividend(pid, day, "CH", "200.00", "70.00")
        self.sell(pid, day, "US", "10", "150.00", fee="1.00")
        self.sell(pid, day, "CH", "5", "10.00")
        self.sell(pid, day, "EQ", "10", "120.00")
        return pid

    def report(self, pid: str, year: int = 2026, today: date = TODAY) -> tax_year.Report:
        found = tax_year.build(self.engine, self.store, pid, year, today)
        assert found is not None
        return found

    def export(self, pid: str, fmt: str, year: int = 2026) -> Any:
        return self.client.get(f"/api/portfolios/{pid}/tax-year/{year}/export?format={fmt}")

    def confirm(self, pid: str, amount: str, year: int = 2027) -> Any:
        return self.client.post(
            f"/api/portfolios/{pid}/tax-year/{year}/allowance", json={"amount": amount}
        )


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> App:
    monkeypatch.setattr(api, "_today", lambda: TODAY)
    return App(tmp_path)


def figures(report: tax_year.Report) -> dict[str, tuple[D | None, str]]:
    return {r.key: (r.amount, r.source) for s in report.sections for r in s.rows}


def test_a_full_year(app: App) -> None:
    pid = app.full_year()
    app.run(pid, date(2027, 1, 4))  # the turn of the year books the Vorabpauschale for 2026
    report = app.report(pid)
    e, b = "estimate", "broker"
    assert figures(report) == {
        "stock_gains": (D("1299.00"), e),
        "stock_losses": (D("50.00"), e),
        "stock_net": (D("1249.00"), e),
        "fund_gains": (D("547.60"), e),
        "fund_losses": (D("0"), e),
        "fund_net": (D("547.60"), e),
        "dividends_gross": (D("300.00"), b),
        "dividends_withholding": (D("85.00"), b),
        "dividends_tax": (D("0"), e),
        "dividends_net": (D("215.00"), e),
        "other_taxable": (D("971.57"), e),
        "kapest": (D("260.14"), e),
        "soli": (D("14.31"), e),
        "church_tax": (D("0"), e),
        "allowance_total": (D("1000.00"), e),
        "allowance_used": (D("1000.00"), e),
        "allowance_unused": (D("0.00"), e),
        "stock_loss_carry": (D("0"), e),
        "other_loss_carry": (D("0"), e),
        "vorab_amount": (D("177.10"), e),
        "vorab_taxable": (D("123.97"), e),
    }
    assert [
        (c.country, c.withheld, c.creditable, c.reclaimable, c.source) for c in report.countries
    ] == [
        ("CH", D("70.00"), D("30.00"), D("40.00"), b),
        ("US", D("15.00"), D("15.00"), D("0.00"), b),
    ]
    assert report.captured_from is None and report.opening_history_unknown
    assert report.open_items == 0 and report.data_until is None
    assert report.vorab_outlook == D("221.76")  # for 2026: not in the sums of 2026


def test_taxes_entered_from_the_broker_are_marked(app: App) -> None:
    pid = app.depot()
    app.run(pid, date(2026, 12, 30))
    # Gain 10 x 150 - 200 = 1300.00; the broker withheld 75.00 + 4.12.
    app.sell(pid, date(2026, 3, 2), "US", "10", "150.00", kapest="75.00", soli="4.12", kist="0.00")
    got = figures(app.report(pid))
    assert got["kapest"] == (D("75.00"), "broker")
    assert got["soli"] == (D("4.12"), "broker")
    assert got["stock_gains"] == (D("1300.00"), "estimate")


def test_a_tax_left_to_the_estimate_of_zero_is_not_from_the_broker(app: App) -> None:
    pid = app.depot()
    app.run(pid, date(2026, 12, 30))
    # Two dividends, German taxes entered for the first only. The second stays inside the
    # allowance: its estimate is 0 and books nothing.
    app.book(pid, kind="dividend", day="2026-03-02", instrument_id="US", gross="100.00",
             withholding="15.00", kapest="10.00", soli="0.55", kist="0.00")  # fmt: skip
    got = figures(app.report(pid))
    assert got["dividends_tax"] == (D("10.55"), "broker")
    assert got["dividends_net"] == (D("74.45"), "broker")
    assert got["kapest"] == (D("10.00"), "broker")
    app.dividend(pid, date(2026, 3, 2), "CH", "20.00", "7.00")
    got = figures(app.report(pid))
    assert got["dividends_tax"] == (D("10.55"), "estimate")
    assert got["dividends_net"] == (D("87.45"), "estimate")
    assert got["kapest"] == (D("10.00"), "estimate")
    assert got["soli"] == (D("0.55"), "estimate")
    assert got["dividends_gross"] == (D("120.00"), "broker")


def test_confirming_waits_for_a_running_job(app: App) -> None:
    pid = app.depot()
    app.run(pid, date(2027, 1, 4))
    r = app.client.post(
        f"/api/portfolios/{pid}/alternatives", json={"alternatives": [{"kind": "keep"}]}
    )
    assert r.status_code == 201, r.text
    (shadow,) = admin.shadow_ids_of(app.engine, pid)
    job_id = r.json()["shadows"][0]["job"]["job_id"]
    while app.client.get(f"/api/jobs/{job_id}").json()["state"] == "running":
        pass
    jobs: api.Jobs = app.client.app.state.jobs  # type: ignore[attr-defined]
    for busy in (pid, shadow):
        jobs.by_id["busy"] = api._Job("busy", busy)
        r = app.confirm(pid, "250.00")
        assert (r.status_code, r.json()["detail"]) == (409, "sim.job_running")
        assert (
            app.client.get(f"/api/portfolios/{pid}").json()["tax_year"]["new_year"]["confirmed"]
            is False
        )
    jobs.by_id["busy"].state = "done"
    assert app.confirm(pid, "250.00").status_code == 201


def test_the_vorabpauschale_of_the_year_itself_is_only_the_outlook(app: App) -> None:
    pid = app.full_year()
    report = app.report(pid, today=date(2027, 1, 2))  # not yet booked: the forecast
    assert report.amount("vorab_amount") == D("177.10")
    assert report.vorab_outlook == D("221.76")
    earlier = app.report(pid, year=2025)  # nothing but the take-over happened in it
    assert earlier.nothing_taxable and earlier.captured_from == START


def test_a_depot_taken_over_in_december(app: App) -> None:
    pid = app.depot(start=DEC15)
    app.run(pid, date(2026, 12, 30))
    report = app.report(pid)
    assert report.captured_from == DEC15
    assert report.nothing_taxable and report.sections == [] and report.countries == []
    assert (report.stock_loss_carry, report.other_loss_carry) == (D("0"), D("0"))
    # The year before the take-over has no report.
    assert tax_year.build(app.engine, app.store, pid, 2025, TODAY) is None
    for text in (app.export(pid, "html").text, app.export(pid, "csv").text,
                 tax_year_text.message(report, "de")):  # fmt: skip
        assert "erfasst ab 15.12.2026" in text
        assert "Seit der Übernahme ist nichts Steuerpflichtiges passiert." in text
        assert "0,00" not in text

    app.dividend(pid, date(2026, 12, 30), "US", "10.00", "1.50")
    report = app.report(pid)
    got = figures(report)
    assert not report.nothing_taxable and report.captured_from == DEC15
    assert got["dividends_net"][0] == D("8.50")
    assert got["allowance_used"][0] == D("10.00")
    assert got["kapest"][0] == D("0")
    text = tax_year_text.message(report, "de")
    assert "erfasst ab 15.12.2026" in text
    assert "nicht für das ganze Steuerjahr" in text


def test_expected_dividends_are_named_and_in_no_sum(app: App) -> None:
    from foliosimlab.app import dividend_expectations as expected

    pid = app.depot()
    app.run(pid, date(2026, 12, 30))
    with app.engine.begin() as c:
        expected.insert(
            c, pid, [expected.DividendExpectation("k", "US", date(2026, 3, 2), D("50"), D("7.5"),
                                                  D("0"), D("0"), D("0"))]
        )  # fmt: skip
    report = app.report(pid)
    assert report.open_items == 1
    assert report.amount("dividends_gross") == D("0")
    assert "1 erwartete Dividenden" in tax_year_text.message(report, "de")


def test_export_as_html_and_csv(app: App) -> None:
    pid = app.full_year()
    page = app.export(pid, "html")
    assert page.status_code == 200
    assert 'attachment; filename="foliosimlab-steuerjahr-2026.html"' in str(page.headers)
    assert "Keine Steuerberatung" in page.text and "260,14 €" in page.text
    table = app.export(pid, "csv")
    assert table.headers["content-type"] == "text/csv; charset=utf-8"
    rows = list(csv.reader(io.StringIO(table.text.lstrip("\ufeff")), delimiter=";"))
    assert ["Einbehaltene Steuern", "Kapitalertragsteuer", "260,14", "Schätzung"] in rows
    assert rows[-1][0].startswith("Keine Steuerberatung")
    assert app.export(pid, "csv", year=2027).status_code == 404  # not closed
    assert app.export("nope", "csv").status_code == 404


def test_a_name_cannot_become_a_formula_or_markup(app: App) -> None:
    pid = app.full_year()
    app.client.patch(f"/api/portfolios/{pid}", json={"name": "<b>=1+1</b>"})
    assert "<b>" not in app.export(pid, "html").text
    assert tax_year_text._cell("=1+1") == "'=1+1"


def test_the_depot_response_carries_the_report_of_real_depots_only(app: App) -> None:
    pid = app.full_year()
    data = app.client.get(f"/api/portfolios/{pid}").json()["tax_year"]
    assert (data["year"], data["reminder"]) == (2026, True)
    assert (data["new_year"]["amount"], data["new_year"]["confirmed"]) == ("1000.00", False)
    app.client.patch(f"/api/portfolios/{pid}", json={"kind": "simulation"})
    assert app.client.get(f"/api/portfolios/{pid}").json()["tax_year"] is None


def test_confirming_a_new_split_applies_from_the_new_year(app: App) -> None:
    pid = app.full_year()
    app.run(pid, date(2027, 1, 4))
    app.dividend(pid, date(2027, 1, 4), "US", "100.00", "15.00")
    assert [e for e in app.ledger.events(pid) if e.event_time.year == 2027
            and isinstance(e, TaxPaid)] == []  # inside the allowance  # fmt: skip
    before = figures(app.report(pid))
    assert app.confirm(pid, "1000.01").status_code == 422
    assert app.confirm(pid, "-1").status_code == 422
    assert app.confirm(pid, "0", year=2026).status_code == 422
    r = app.confirm(pid, "0.00")
    assert r.status_code == 201, r.text
    # No allowance left here: 25 % x 100 - 15 = 10.00, Soli 0.55, booked for the January
    # dividend. (The tax on the Vorabpauschale for 2026 is the broker's to debit, not booked.)
    taxes = {
        e.kind: e.amount.amount
        for e in app.ledger.events(pid)
        if isinstance(e, TaxPaid) and e.event_time.year == 2027
    }
    assert taxes == {"kapest": D("10.00"), "soli": D("0.55")}
    assert figures(app.report(pid)) == before  # the closed year is unchanged
    data = app.client.get(f"/api/portfolios/{pid}").json()["tax_year"]
    assert data["reminder"] is False and data["new_year"]["amount"] == "0.00"


def test_the_alternatives_follow_the_confirmed_allowance(app: App) -> None:
    pid = app.depot()
    app.run(pid, date(2027, 1, 4))
    r = app.client.post(
        f"/api/portfolios/{pid}/alternatives", json={"alternatives": [{"kind": "keep"}]}
    )
    assert r.status_code == 201, r.text
    (shadow,) = admin.shadow_ids_of(app.engine, pid)
    job_id = r.json()["shadows"][0]["job"]["job_id"]
    while app.client.get(f"/api/jobs/{job_id}").json()["state"] == "running":
        pass
    assert app.confirm(pid, "250.00").status_code == 201
    sim = Simulator(app.ledger, app.store, app.engine)
    assert sim.config(shadow).allowance_by_year == ((2027, D("250.00")),)


def opt_in(app: App) -> None:
    notifications.save_token(app.store.data_dir, "1:synthetic")
    notifications.save_settings(
        app.engine, notifications.NotificationSettings(True, "42", ["new_decision"], None, D(0))
    )


def notify(app: App, day: date, bot: Telegram) -> list[str]:
    before = len(bot.texts)
    notifications.notify_run(
        app.engine, app.store.data_dir, {"portfolios": []}, "ok", day.isoformat(), bot
    )
    return [t for t in bot.texts[before:] if "Vorabpauschale 2026, Abbuchung" not in t]


def test_one_report_and_one_reminder_at_the_first_run_in_january(app: App) -> None:
    opt_in(app)
    pid = app.full_year()
    bot = Telegram()
    assert notify(app, date(2026, 12, 31), bot) == []
    bot.status = 500  # a failed send is tried again
    assert notify(app, date(2027, 1, 19), bot) == []
    bot.status = 200
    report, reminder = notify(app, date(2027, 1, 20), bot)  # any day in January
    head, _, report = report.partition("\n\n")  # sent late: names the day of its run (#417)
    assert head == "Nachträglich zugestellt: Meldung zum Lauf vom 19.01.2027."
    assert report.startswith("Steuerjahr 2026 abgeschlossen – Depot „Echt“")
    assert "- Kapitalertragsteuer: 260,14 € (Schätzung)" in report
    assert "- Dividenden brutto: 300,00 € (vom Broker)" in report
    assert "- CH: beim Quellenstaat erstattbar: 40,00 € (Schätzung)" in report
    assert report.endswith("Keine Steuerberatung.")
    assert "Freistellungsauftrag 2027 noch nicht bestätigt" in reminder
    assert "1.000,00 € von 1.000,00 €" in reminder
    assert notify(app, date(2027, 1, 21), bot) == []
    assert app.report(pid).year == 2026


def test_no_reminder_once_confirmed_and_no_message_after_january(app: App) -> None:
    opt_in(app)
    pid = app.full_year()
    assert app.confirm(pid, "1000.00").status_code == 201
    bot = Telegram()
    assert notify(app, date(2027, 2, 1), bot) == []
    (report,) = notify(app, date(2027, 1, 5), bot)
    assert report.startswith("Steuerjahr 2026")


def test_losses_carry_into_the_new_year(app: App) -> None:
    pid = app.depot()
    app.run(pid, date(2026, 12, 30))
    app.sell(pid, date(2026, 3, 2), "CH", "10", "5.00")  # 50 - 200 = -150.00
    report = app.report(pid)
    assert report.amount("stock_loss_carry") == D("150.00")
    new = tax_year.new_year(Simulator(app.ledger, app.store, app.engine), pid, TODAY, report)
    assert new.stock_loss_carry == D("150.00")
