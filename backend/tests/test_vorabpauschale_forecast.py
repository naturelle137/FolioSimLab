"""Vorabpauschale forecast, expected debit and recorded debit of a real depot (#404).

Golden figures are computed by hand from § 18, § 19, § 20 InvStG and § 32d Abs. 1 EStG.
Basiszins 2026: 3.20 %; Basisertrag = value on 2 Jan x 70 % x 3.20 %. Three funds, 100 units:

* equity fund 100.00 -> 110.00: Basisertrag 100 x 100 x 0.7 x 0.032 = 224.00, below the gain of
  1000.00; 30 % free -> 156.80 taxable; alone: 39.20 + Soli 2.16 = 41.36
* mixed fund 50.00 -> 55.00: 112.00, 15 % free -> 95.20; alone: 23.80 + 1.31 = 25.11
* bond fund 100.00 -> 100.50: Basisertrag 224.00 capped by the gain of 50.00; nothing free;
  alone: 12.50 + 0.69 = 13.19

Together: Vorabpauschale 386.00, taxable 302.00 -> without an exemption order 75.50 + 4.15 =
79.65; with the full Sparer-Pauschbetrag of 2027 (1000.00) nothing.
"""

import json
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from foliosimlab.app import notifications, shadows
from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import vorabpauschale_forecast as forecast
from foliosimlab.core.events import Deposit, Sell, TaxPaid, Vorabpauschale
from foliosimlab.data import update
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind, FundTaxType
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MANUAL
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.engine import Simulator
from foliosimlab.tax import rules
from test_real_booking import App as Base

NOW = datetime(2026, 1, 1, tzinfo=UTC)
JAN, TAKEOVER, DEC = date(2026, 1, 2), date(2026, 3, 2), date(2026, 12, 22)
NEXT = date(2027, 1, 4)
TODAY = date(2026, 12, 22)
FUNDS = {
    "EQ": ("IE000SYNTH11", FundTaxType.EQUITY_FUND, "100", "110"),
    "MX": ("IE000SYNTH12", FundTaxType.MIXED_FUND, "50", "55"),
    "BD": ("IE000SYNTH13", FundTaxType.OTHER_FUND, "100", "100.50"),
}


class App(Base):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        master = InstrumentMaster(self.engine)
        for iid, (isin, kind, jan, dec) in FUNDS.items():
            master.upsert(
                Instrument(iid, f"Synthetic {iid}", "EUR", DataType.ETF, isin, kind)
            )  # fmt: skip
            self.bars(iid, {JAN: jan, TAKEOVER: jan, DEC: dec})

    def depot(self, funds: tuple[str, ...] = ("EQ", "MX", "BD"), units: str = "100",
              cash: str | None = None, **config: Any) -> str:  # fmt: skip
        body = {
            "start_date": TAKEOVER.isoformat(),
            "start_capital": "0",
            "opening_positions": [
                {"isin": FUNDS[f][0], "quantity": units, "avg_cost": "40"} for f in funds
            ],
            "freistellungsauftrag_share": "1",
            **config,
        }
        r = self.client.post("/api/portfolios", json={"name": "Echt", "config": body})
        assert r.status_code == 201, r.text
        pid = str(r.json()["portfolio_id"])
        self.run(pid, TAKEOVER)
        if cash:
            self.book(pid, kind="deposit", day=TAKEOVER.isoformat(), amount=cash)
        self.run(pid, DEC)
        return pid

    def items(self, pid: str, today: date = TODAY) -> list[forecast.Item]:
        return forecast.status(self.engine, self.store, pid, today)

    def turn(self, pid: str) -> None:
        for iid, (_, _, _, dec) in FUNDS.items():
            self.bars(iid, {date(2026, 12, 30): dec, NEXT: dec})
        self.run(pid, NEXT)

    def record(self, pid: str, amount: str, day: date = NEXT, year: int = 2026) -> Any:
        return self.client.post(
            f"/api/portfolios/{pid}/vorabpauschale/{year}",
            json={"amount": amount, "day": day.isoformat()},
        )

    def taxes(self, pid: str) -> list[TaxPaid]:
        return [e for e in self.ledger.events(pid) if isinstance(e, TaxPaid)]


@pytest.fixture
def app(tmp_path: Path) -> App:
    return App(tmp_path)


def test_forecast_of_equity_mixed_and_bond_fund(app: App) -> None:
    pid = app.depot(cash="100.00")
    (item,) = app.items(pid)
    assert (item.year, item.state, item.basiszins, item.allowance) == (
        2026, "forecast", D("0.0320"), D("1000"),
    )  # fmt: skip
    lines = {f.instrument_id: f for f in item.funds}
    got = {
        k: (f.value_start, f.basisertrag, f.gain, f.vorabpauschale, f.taxable, f.tax)
        for k, f in lines.items()
    }
    assert got == {
        "EQ": (D("10000.00"), D("224.00"), D("1000.00"), D("224.00"), D("156.80"), D("41.36")),
        "MX": (D("5000.00"), D("112.00"), D("500.00"), D("112.00"), D("95.20"), D("25.11")),
        "BD": (D("10000.00"), D("224.00"), D("50.00"), D("50.00"), D("50.00"), D("13.19")),
    }
    assert {f.end_day for f in item.funds} == {DEC}
    assert (item.vorabpauschale, item.tax_allowance, item.tax_no_allowance) == (
        D("386.00"), D("0.00"), D("79.65"),
    )  # fmt: skip
    assert (item.cash, item.cash_check, item.missing) == (D("100.00"), "covered", None)
    assert item.upper_estimate  # taken over in 2026


def test_cash_short_without_an_exemption_order(app: App) -> None:
    pid = app.depot(cash="50.00")
    (item,) = app.items(pid)
    assert (item.cash_check, item.missing, item.covered_with_allowance) == (
        "short", D("29.65"), True,
    )  # fmt: skip


def test_the_new_years_allowance_counts_although_this_years_is_used_up(app: App) -> None:
    pid = app.depot(units="10000")
    # 2026 realises 200 units with a gain of (110 - 40) x 200 = 14000.00: the 2026 allowance is gone
    app.book(pid, kind="sell", day=DEC.isoformat(), instrument_id="EQ", quantity="200",
             price="110")  # fmt: skip
    (item,) = app.items(pid)
    eq = next(f for f in item.funds if f.instrument_id == "EQ")
    # 9800 units: 9800 x 100 x 0.7 x 0.032 = 21952.00; MX 11200.00; BD capped 5000.00
    assert eq.vorabpauschale == D("21952.00")
    # taxable 15366.40 + 9520.00 + 5000.00 = 29886.40; minus 1000.00 of 2027:
    # 28886.40 x 25 % = 7221.60, Soli 397.19 -> 7618.79
    assert item.tax_allowance == D("7618.79")
    assert item.tax_no_allowance == D("7882.54")  # 7471.60 + 410.94


def late_fund(app: App, monkeypatch: pytest.MonkeyPatch, dec: str = "11") -> None:
    """A fund whose price history begins in March: no price at the start of 2026."""
    InstrumentMaster(app.engine).upsert(
        Instrument("LATE", "Synthetic LATE", "EUR", DataType.ETF, "IE000SYNTH14",
                   FundTaxType.EQUITY_FUND)
    )  # fmt: skip
    app.bars("LATE", {TAKEOVER: "10", DEC: dec})
    monkeypatch.setitem(FUNDS, "LATE", ("IE000SYNTH14", FundTaxType.EQUITY_FUND, "10", dec))


def test_missing_data_is_not_modelled(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    late_fund(app, monkeypatch)
    pid = app.depot(funds=("EQ", "LATE"), cash="1000.00")
    (item,) = app.items(pid)
    late = next(f for f in item.funds if f.instrument_id == "LATE")
    assert (late.reason, late.vorabpauschale) == ("price_history", None)
    assert (item.complete, item.cash_check) == (False, "unknown")
    monkeypatch.delitem(rules.BASISZINS, 2026)
    (item,) = app.items(pid)
    assert {f.reason for f in item.funds} == {"basiszins"}
    assert (item.tax_allowance, item.tax_no_allowance) == (None, None)


def test_a_late_price_history_stays_not_modelled_after_the_turn_of_the_year(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    opt_in(app)
    late_fund(app, monkeypatch)
    pid = app.depot(funds=("EQ", "LATE"), cash="1000.00")
    app.turn(pid)
    # the booking is unchanged: 100 x 10 x 0.7 x 0.032 = 22.40 from the March price
    records = [e for e in app.ledger.events(pid) if isinstance(e, Vorabpauschale)]
    assert {r.instrument_id: r.amount.amount for r in records} == {
        "EQ": D("224.00"), "LATE": D("22.40"),
    }  # fmt: skip

    def check(state: str) -> forecast.Item:
        (item,) = app.items(pid, NEXT)
        late = next(f for f in item.funds if f.instrument_id == "LATE")
        assert (late.reason, late.vorabpauschale, late.tax) == ("price_history", None, None)
        assert (item.state, item.complete, item.vorabpauschale) == (state, False, D("224.00"))
        return item

    item = check("expected")
    assert (item.tax_no_allowance, item.cash_check) == (D("41.36"), "unknown")
    (text,) = notify(app, NEXT, Telegram())
    assert "Synthetic LATE: nicht modelliert (Kurshistorie" in text
    assert "nicht prüfbar" in text and "reicht, auch" not in text
    assert "hier 0 € ist: 41,36 €" in text
    assert app.record(pid, "42.20").status_code == 201
    check("recorded")


def test_only_a_late_fund_without_a_booked_amount_still_waits_for_the_broker(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    opt_in(app)
    late_fund(app, monkeypatch, dec="10")  # flat since March: 0 is booked
    pid = app.depot(funds=("LATE",), cash="100.00")
    bot = Telegram()
    (text,) = notify(app, date(2026, 12, 24), bot)
    assert "Synthetic LATE: nicht modelliert" in text and "Steuer" not in text
    assert "obere Schätzung" not in text and not app.items(pid)[0].upper_estimate
    app.turn(pid)
    record = next(e for e in app.ledger.events(pid) if isinstance(e, Vorabpauschale))
    assert record.amount.amount == 0
    (item,) = app.items(pid, NEXT)
    assert (item.state, item.funds[0].reason) == ("expected", "price_history")
    assert (item.tax_no_allowance, item.tax_allowance, item.cash_check) == (None, None, "unknown")
    url = f"/api/portfolios/{pid}/summary"
    assert app.client.get(url).json()["expected_vorab"] == [2026]
    assert app.record(pid, "3.00").status_code == 201
    assert app.cash(pid) == D("97.00")
    assert app.items(pid, NEXT)[0].state == "recorded"
    assert app.client.get(url).json()["expected_vorab"] == []
    # a later sale neither refunds nor repeats the broker's debit
    app.book(pid, kind="sell", day=NEXT.isoformat(), instrument_id="LATE", quantity="100",
             price="10")  # fmt: skip
    assert app.cash(pid) == D("1097.00")


def test_no_card_before_15_december_or_for_a_simulation(app: App) -> None:
    pid = app.depot()
    assert app.items(pid, date(2026, 12, 14)) == []
    admin.update(app.engine, pid, kind="simulation")
    assert app.items(pid) == []


def test_real_depot_books_no_estimate_at_the_turn_of_the_year(app: App) -> None:
    pid = app.depot(cash="10.00")
    app.turn(pid)
    events = app.ledger.events(pid)
    records = [e for e in events if isinstance(e, Vorabpauschale)]
    assert {r.instrument_id: r.amount.amount for r in records} == {
        "EQ": D("224.00"), "MX": D("112.00"), "BD": D("50.00"),
    }  # fmt: skip
    assert app.taxes(pid) == []
    assert [e.amount.amount for e in events if isinstance(e, Deposit)] == [D("10.00")]
    assert not [d for d in list_decisions(app.engine, pid) if d.kind == "tax_shortfall"]
    assert app.cash(pid) == D("10.00")
    (item,) = app.items(pid, NEXT)
    assert (item.year, item.state, item.cash_check, item.missing) == (
        2026, "expected", "short", D("69.65"),
    )  # fmt: skip
    # running again books nothing either
    app.run(pid, NEXT)
    assert app.taxes(pid) == []


def test_the_recorded_debit_replaces_the_estimate(app: App) -> None:
    pid = app.depot(cash="10.00")
    app.turn(pid)
    r = app.record(pid, "42.20")
    assert r.status_code == 201, r.text
    # 42.20 / 1.055 = 40.00 KapESt, Soli 2.20; 32.20 are paid in
    assert [(t.kind, t.amount.amount, t.source) for t in app.taxes(pid)] == [
        ("kapest", D("40.00"), "real"), ("soli", D("2.20"), "real"),
    ]  # fmt: skip
    assert app.cash(pid) == D("0.00")
    paid_in = [e for e in app.ledger.events(pid) if isinstance(e, Deposit)][-1]
    assert (paid_in.amount.amount, paid_in.source) == (D("32.20"), "real")
    (item,) = app.items(pid, NEXT)
    assert (item.state, item.recorded_amount, item.recorded_paid_in) == (
        "recorded", D("42.20"), D("32.20"),
    )  # fmt: skip
    assert app.record(pid, "1.00").json()["detail"] == "real.vorab_recorded"
    assert app.items(pid, date(2027, 3, 1)) == []
    # reversing one entry takes the whole record back
    seq = app.taxes(pid)[1].sequence
    r = app.client.post(f"/api/portfolios/{pid}/real-bookings/{seq}/reverse", json={})
    assert r.status_code == 201, r.text
    assert app.taxes(pid) == [] and app.cash(pid) == D("10.00")
    assert app.items(pid, NEXT)[0].state == "expected"


def test_not_debited_books_no_money_and_the_lot_keeps_its_amount(app: App) -> None:
    pid = app.depot(cash="100.00")
    app.turn(pid)
    assert app.record(pid, "0").status_code == 201
    assert [t.amount.amount for t in app.taxes(pid)] == [D("0.00")]
    assert app.cash(pid) == D("100.00")
    # § 19 Abs. 1 InvStG: the sale deducts the Vorabpauschale of 224.00.
    # 100 x 110 - 100 x 40 - 224 = 6776.00, 30 % free -> 4743.20; 2027 allowance:
    # 1000 - 302.00 (used by the Vorabpauschale) = 698.00 -> 4045.20 x 25 % = 1011.30,
    # Soli 55.62 -> the cumulative 1066.92; nothing is refunded or charged for 2026
    app.book(pid, kind="sell", day=NEXT.isoformat(), instrument_id="EQ", quantity="100",
             price="110")  # fmt: skip
    sale = next(e for e in app.ledger.events(pid) if isinstance(e, Sell))
    got = {
        t.kind: t.amount.amount
        for t in app.taxes(pid)
        if str(t.causation_id).endswith(f":{sale.sequence}")
    }
    assert got == {"kapest": D("1011.30"), "soli": D("55.62")}


def test_no_refund_of_tax_that_was_never_debited(app: App) -> None:
    pid = app.depot(units="10000", cash="100.00")
    app.turn(pid)
    assert app.record(pid, "0").status_code == 201
    # a loss in 2027 lowers the year's income below the Vorabpauschale: nothing comes back
    app.book(pid, kind="sell", day=NEXT.isoformat(), instrument_id="BD", quantity="10000",
             price="10")  # fmt: skip
    assert app.cash(pid) == D("100100.00")


def test_an_estimate_booked_before_stays_and_can_be_replaced(app: App) -> None:
    pid = app.depot(units="10000", cash="100.00")
    admin.update(app.engine, pid, kind="simulation")  # as booked by an earlier version
    app.turn(pid)
    admin.update(app.engine, pid, kind="real")
    assert app.taxes(pid)
    (item,) = app.items(pid, NEXT)
    assert (item.state, item.estimate_booked) == ("expected", True)
    assert app.record(pid, "50.00").status_code == 201
    assert [t.source for t in app.taxes(pid)] == ["real", "real"]
    # the estimate's payment into the depot is gone with it
    assert [e.source for e in app.ledger.events(pid) if isinstance(e, Deposit)] == ["real"]
    assert app.cash(pid) == D("50.00")


def test_a_simulation_still_pays_the_tax_at_the_turn_of_the_year(app: App) -> None:
    pid = app.depot(units="10000", cash="100.00")
    admin.update(app.engine, pid, kind="simulation")
    app.turn(pid)
    assert app.taxes(pid)
    assert [d.kind for d in list_decisions(app.engine, pid)].count("tax_shortfall") == 1


def test_recording_is_refused_without_a_booked_year_or_too_early(app: App) -> None:
    pid = app.depot(cash="100.00")
    assert app.record(pid, "1.00", DEC).json()["detail"].startswith("real.vorab_day_early")
    app.turn(pid)
    assert app.record(pid, "1.00", year=2025).json()["detail"] == "real.vorab_unknown"
    assert app.record(pid, "-1.00").json()["detail"].startswith("real.must_not_be_negative")
    assert app.record(pid, "1.001").json()["detail"].startswith("real.amount_not_cents")


class Telegram:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.status = 200

    def __call__(self, url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        if self.status == 200:
            self.texts.append(json.loads(body)["text"])
        return self.status, b"{}"


def notify(app: App, day: date, bot: Telegram) -> list[str]:
    """The Vorabpauschale messages of one run that advanced nothing (the tax-year ones of
    January are tested in ``test_tax_year``)."""
    before = len(bot.texts)
    notifications.notify_run(
        app.engine, app.store.data_dir, {"portfolios": []}, "ok", day.isoformat(), bot
    )
    return [
        t for t in bot.texts[before:] if "Steuerjahr" not in t and "noch nicht bestätigt" not in t
    ]


def opt_in(app: App) -> None:
    notifications.save_token(app.store.data_dir, "1:synthetic")
    notifications.save_settings(
        app.engine, notifications.NotificationSettings(True, "42", ["new_decision"], None, D(0))
    )


def test_one_message_in_the_last_week_and_one_after_the_debit(app: App) -> None:
    opt_in(app)
    pid = app.depot(cash="50.00")
    bot = Telegram()
    assert notify(app, date(2026, 12, 23), bot) == []
    bot.status = 500  # a failed send is tried again
    assert notify(app, date(2026, 12, 24), bot) == []
    bot.status = 200
    (text,) = notify(app, date(2026, 12, 26), bot)
    assert "Vorabpauschale 2026, Abbuchung durch den Broker Anfang 2027 (Schätzung)" in text
    assert "Synthetic EQ: Vorabpauschale 224,00 €, Steuer ohne Freibetrag 41,36 €" in text
    assert "Sparer-Pauschbetrag 2027: 0,00 €" in text and "hier 0 € ist: 79,65 €" in text
    assert "fehlen 29,65 €" in text and "keine Anlageberatung" in text
    assert notify(app, date(2026, 12, 28), bot) == []
    app.turn(pid)
    assert notify(app, NEXT, bot) == []  # already sent before the turn of the year
    assert app.record(pid, "42.20").status_code == 201
    (text,) = notify(app, NEXT, bot)
    assert "Vorabpauschale 2026 erfasst: 42,20 € am 04.01.2027 abgebucht" in text
    assert notify(app, NEXT, bot) == []


def test_sent_at_the_first_run_after_an_upgrade_before_the_debit(app: App) -> None:
    opt_in(app)
    pid = app.depot(cash="100.00")
    app.turn(pid)
    (text,) = notify(app, NEXT, Telegram())
    assert "(Schätzung)" in text and "reicht, auch ohne Freistellungsauftrag" in text


def test_silent_without_a_vorabpauschale(app: App) -> None:
    opt_in(app)
    app.bars("EQ", {date(2026, 12, 23): "90"})  # a loss year
    app.depot(funds=("EQ",))
    assert notify(app, date(2026, 12, 24), Telegram()) == []


def test_the_update_fills_the_year_of_a_history_that_began_with_a_typed_price(app: App) -> None:
    asked: list[date] = []
    typed = date(2026, 11, 2)
    app.store.write_bars([Bar("ZZ", typed, D(1), D(1), None, MANUAL, "t:n")], NOW)
    app.bars("BBB", {date(2026, 11, 2): "1"})  # the provider's own history, simply short
    master = InstrumentMaster(app.engine)
    master.upsert(
        Instrument("ZZ", "Synthetic ZZ", "EUR", DataType.ETF, "IE000SYNTH19",
                   FundTaxType.EQUITY_FUND)
    )  # fmt: skip

    class Market:
        def capabilities(self) -> Any:
            return SimpleNamespace(provider_id="t")

    class Fx:
        def capabilities(self) -> Any:
            return SimpleNamespace(provider_id="fx")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(update, "refresh", lambda m, s, e, iid, start, *_: asked.append(start))
        for only in ("ZZ", "EQ"):
            update.update_all(app.engine, app.store, Market(), Fx(), date(2027, 1, 5), only={only})  # type: ignore[arg-type]
    # in January still the year before; a history reaching back gets the usual overlap only
    assert asked == [date(2026, 1, 1), date(2026, 12, 15)]


def test_the_recorded_debit_reaches_only_the_unchanged_depot(app: App) -> None:
    """The unchanged depot is debited like the depot, with its payment (#402). Another shadow
    pays its own tax; the depot's payment for it would give it the money twice."""
    pid = app.depot(cash="10.00")
    r = app.client.post(
        f"/api/portfolios/{pid}/alternatives",
        json={"alternatives": [{"kind": "keep"}, {"kind": "rebalance"}]},
    )
    assert r.status_code == 201, r.text
    ids = {s.kind: s.shadow_id for s in shadows.list_shadows(app.engine, pid)}
    keep, other = ids["keep"], ids["rebalance"]
    app.turn(pid)
    app.run(keep, NEXT)
    app.run(other, NEXT)
    assert app.record(pid, "42.20").status_code == 201
    sim = Simulator(app.ledger, app.store, app.engine)
    flows = [f.event for f in sim.mirrored_flows(other)]
    assert [e.amount.amount for e in flows if isinstance(e, Deposit)] == [D("10.00")]
    assert not [e for e in flows if isinstance(e, TaxPaid)]
    paid = [e.amount.amount for e in (f.event for f in sim.mirrored_flows(keep))
            if isinstance(e, Deposit)]  # fmt: skip
    assert paid == [D("10.00"), D("32.20")]  # 42.20 debited, 10.00 cash
    app.run(keep, NEXT)
    assert app.ledger.state(keep).cash == app.ledger.state(pid).cash
    out = app.client.get(f"/api/portfolios/{pid}/alternatives").json()
    (row,) = [a for a in out["alternatives"] if a["kind"] == "keep"]
    assert out["as_of"] == NEXT.isoformat()  # across the turn of the year
    assert (row["value"], row["net_liquidation_value"], row["difference"]) == (
        out["depot"]["value"], out["depot"]["net_liquidation_value"], "0.00",
    )  # fmt: skip


def test_the_expected_debit_is_an_open_item_until_recorded(app: App) -> None:
    pid = app.depot(cash="100.00")
    app.turn(pid)
    url = f"/api/portfolios/{pid}/summary"
    assert app.client.get(url).json()["expected_vorab"] == [2026]
    assert app.record(pid, "0").status_code == 201
    assert app.client.get(url).json()["expected_vorab"] == []


def test_an_unconfirmed_distribution_counts_as_at_the_booking(app: App) -> None:
    # 1.00 per unit on 100 units, expected only: Basisertrag 224.00 - 100.00 = 124.00, both in
    # the forecast and in the amount booked at the turn of the year
    app.store.write_actions(
        [CorporateAction("EQ", date(2026, 6, 1), CorporateActionKind.DIVIDEND, D("1"), "t", "t:d")],
        NOW,
    )
    app.bars("EQ", {date(2026, 6, 1): "100"})
    pid = app.depot(funds=("EQ",))
    (item,) = app.items(pid)
    (line,) = item.funds
    assert (line.distributions, line.vorabpauschale) == (D("100.00"), D("124.00"))
    app.turn(pid)
    record = next(e for e in app.ledger.events(pid) if isinstance(e, Vorabpauschale))
    assert record.amount.amount == D("124.00")
    (item,) = app.items(pid, NEXT)
    assert (item.funds[0].distributions, item.funds[0].vorabpauschale) == (
        D("100.00"), D("124.00"),
    )  # fmt: skip


def test_the_unchanged_depot_pays_in_a_debit_it_has_no_cash_for(app: App) -> None:
    """The depot paid the debit from the proceeds of a sale the unchanged depot did not make:
    there the investor pays it in (§ 44 Abs. 1 Satz 7, Abs. 1b EStG), and the run goes on."""
    pid = app.depot(cash="0.01")
    r = app.client.post(
        f"/api/portfolios/{pid}/alternatives", json={"alternatives": [{"kind": "keep"}]}
    )
    assert r.status_code == 201, r.text
    (keep,) = admin.shadow_ids_of(app.engine, pid)
    app.turn(pid)
    r = app.client.post(
        f"/api/portfolios/{pid}/real-bookings",
        json={"kind": "sell", "day": NEXT.isoformat(), "instrument_id": "BD",
              "quantity": "10", "price": "100"},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    assert app.record(pid, "42.20").status_code == 201
    app.run(keep, NEXT)
    assert app.ledger.state(keep).cash.get("EUR", D(0)) == D("0")
    paid = [e for e in app.ledger.events(keep) if isinstance(e, Deposit)]
    assert sum((e.amount.amount for e in paid), D(0)) == D("42.20")
