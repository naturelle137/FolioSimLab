"""Weekly digest (#358): week and year change, dividends, realised gains, taxes, allowance."""

import json
import sys
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from foliosimlab.app import notifications as n
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.events import Buy, Deposit, DividendPaid, Sell
from foliosimlab.core.instruments import Instrument as CoreInstrument
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.money import Money
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import Bar
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.perf.depot_summary import depot_summary
from foliosimlab.sim.config import OpeningPosition, SimConfig
from foliosimlab.sim.engine import Simulator

sys.path.insert(0, str(Path(__file__).parent))
from test_notifications import TOKEN, Fake  # noqa: E402

NOW = datetime(2024, 3, 1, tzinfo=UTC)
THURSDAY = date(2024, 3, 7)  # the Friday after it (2024-03-08) has no close: a holiday


def eur(v: str) -> Money:
    return Money(D(v), "EUR")


def _t(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 17, tzinfo=UTC)


def build(tmp_path: Path, engine: Engine, taken_over: bool = False) -> Simulator:
    """Hand-computed depot "g": 1000 A bought at 10 on 2023-12-29 for 10 000 EUR.

    Closes of A: 2023-12-29 10, 2024-02-29 12, 2024-03-07 (Thursday) 15; no close on Friday.
    2024-03-05: dividend 100.00 EUR; 2024-03-07: 380 A sold at 15.
    """
    ledger, store = LedgerService(engine), MarketStore(tmp_path)
    ledger.add_instrument(CoreInstrument("A", InstrumentType.STOCK, "EUR"))
    InstrumentMaster(engine).upsert(Instrument("A", "Alpha AG", "EUR", DataType.EQUITY))
    closes = [(date(2023, 12, 29), "10"), (date(2024, 2, 29), "12"), (THURSDAY, "15")]
    store.write_bars([Bar("A", d, D(c), None, None, "t", f"t:A:{d}") for d, c in closes], NOW)
    opening = (OpeningPosition("A", D(1000), D(10), None),) if taken_over else ()
    cfg = SimConfig(("A",), date(2023, 12, 29), D(0), opening_positions=opening)
    sim = Simulator(ledger, store, engine)
    sim.create("g", "Mein Depot", cfg, NOW)
    first = _t(date(2023, 12, 29))
    ledger.record([Deposit(portfolio_id="g", event_time=first, amount=eur("10000")),
                   Buy(portfolio_id="g", event_time=first, instrument_id="A",
                       quantity=D(1000), price=D(10), currency="EUR")])  # fmt: skip
    ledger.record([DividendPaid(portfolio_id="g", event_time=_t(date(2024, 3, 5)),
                                instrument_id="A", gross=eur("100"), withholding=eur("0"),
                                net=eur("100")),
                   Sell(portfolio_id="g", event_time=_t(THURSDAY), instrument_id="A",
                        quantity=D(380), price=D(15), currency="EUR")])  # fmt: skip
    with engine.begin() as c:
        for d, cash, pos in (
            (date(2023, 12, 29), 0, 10000_00),
            (date(2024, 2, 29), 0, 12000_00),
            (THURSDAY, 5800_00, 9300_00),
        ):
            c.execute(text("INSERT INTO valuation_snapshot VALUES ('g',:d,:c,:v,:t,0)"),
                      {"d": d.isoformat(), "c": cash, "v": pos, "t": cash + pos})  # fmt: skip
        c.execute(text("UPDATE sim_portfolio SET last_day=:d"), {"d": THURSDAY.isoformat()})
    return sim


GOLDEN_DE = "\n".join(
    [
        "Wochenbericht Depot „Mein Depot“ – Stand 07.03.2024",
        "Wert: 15.100,00 €",
        "Woche: +3.100,00 € (+25,83 %)",
        "Jahr 2024 bis heute: +5.100,00 € (+51,00 %)",
        "Dividenden 2024 (netto): 100,00 €",
        "Realisierte Gewinne 2024: +1.900,00 €",
        "Steuern 2024 (Kapitalertragsteuer, Soli, Kirchensteuer): 263,75 €",
        "Sparer-Pauschbetrag 2024: 1.000,00 € von 1.000,00 € genutzt, 0,00 € übrig",
    ]
)


def test_golden_week_with_dividend_sale_and_allowance(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build(tmp_path, app.state.engine)
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "g")
    # value 5 800 cash + 620 x 15 = 15 100. Week: base 2024-02-29 = 12 000, no flow in between:
    # 3 100 = 25.83 %. Year: base 2023-12-29 = 10 000: 5 100 = 51 %.
    # Income: sale gain 380 x (15 - 10) = 1 900 (§ 20 Abs. 2 EStG) + dividend 100 (§ 20 Abs. 1
    # EStG) = 2 000; less allowance 1 000 (§ 20 Abs. 9 EStG) = 1 000 taxable: KapESt 25 % =
    # 250.00, Soli 5.5 % = 13.75 (§ 3, § 4 SolZG), no church tax: 263.75.
    assert s.realised is not None and s.allowance is not None and s.dividends is not None
    assert (s.realised.gains, s.realised.other_income, s.realised.taxes) == (
        D(1900),
        D(100),
        D("263.75"),
    )
    assert (s.allowance.used, s.allowance.left, s.dividends.received_net) == (D(1000), D(0), D(100))
    assert n.render_weekly(s, "de") == GOLDEN_DE
    assert n.render_weekly(s, "en") == "\n".join(
        [
            'Weekly digest, depot "Mein Depot" as of 2024-03-07',
            "Value: €15,100.00",
            "Week: +€3,100.00 (+25.83 %)",
            "Year 2024 to date: +€5,100.00 (+51.00 %)",
            "Dividends 2024 (net): €100.00",
            "Realised gains 2024: +€1,900.00",
            "Taxes 2024 (income tax, solidarity surcharge, church tax): €263.75",
            "Saver's allowance 2024: €1,000.00 of €1,000.00 used, €0.00 left",
        ]
    )


def test_taken_over_depot_marks_tax_figures_as_estimates(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build(tmp_path, app.state.engine, taken_over=True)
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "g")
    lines = n.render_weekly(s, "de").split("\n")
    assert [x for x in lines if x.endswith("(geschätzt)")] == [
        x for x in lines if x.startswith(("Realisierte", "Steuern", "Sparer"))
    ] and len(lines) == 8  # fmt: skip
    assert "(estimated)" in n.render_weekly(s, "en")


def test_missing_price_gives_a_visible_gap_not_a_guess(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build(tmp_path, app.state.engine)
    MarketStore(tmp_path).retire("A")
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "g")
    block = n.render_weekly(s, "de")
    assert "nicht verfügbar" in block and "Realisierte Gewinne 2024" not in block


def test_target_day_and_holiday_friday() -> None:
    assert n.weekly_target(date(2024, 3, 8), 4) == date(2024, 3, 8)  # Friday itself
    assert n.weekly_target(date(2024, 3, 10), 4) == date(2024, 3, 8)  # Sunday after
    assert n.weekly_target(date(2024, 3, 11), 4) == date(2024, 3, 8)  # Monday catch-up
    assert n.weekly_target(date(2024, 3, 7), 4) == date(2024, 3, 1)  # Thursday: not yet
    assert n.week_key(date(2024, 1, 1)) == "2024-W01"


def _setup(tmp_path: Path, events: list[str] | None = None) -> tuple[Engine, Fake]:
    app = create_app(tmp_path)
    build(tmp_path, app.state.engine)
    n.save_token(tmp_path, TOKEN)
    n.save_settings(
        app.state.engine,
        n.NotificationSettings(True, "42", events or ["weekly_digest"], quiet_pct=D(0)),
    )
    return app.state.engine, Fake()


def _run(engine: Engine, tmp_path: Path, fake: Fake, day: str) -> dict[str, object]:
    return n.notify_run(engine, tmp_path, {"portfolios": []}, "ok", day, fake)


def test_holiday_friday_sends_thursdays_figures_once_per_week(tmp_path: Path) -> None:
    engine, fake = _setup(tmp_path)
    assert _run(engine, tmp_path, fake, "2024-03-07") == {"status": "skipped"}  # Thursday
    assert fake.calls == []
    assert _run(engine, tmp_path, fake, "2024-03-08") == {"status": "sent"}  # holiday Friday
    (call,) = fake.calls
    text_ = json.loads(call[1])["text"]
    assert text_ == f"{GOLDEN_DE}\n\nSimulation, keine Anlageberatung."
    for later in ("2024-03-08", "2024-03-09", "2024-03-11"):  # same week: never twice
        assert _run(engine, tmp_path, fake, later) == {"status": "skipped"}
    assert len(fake.calls) == 1


def test_missed_digest_is_caught_up_on_monday_but_not_later(tmp_path: Path) -> None:
    engine, fake = _setup(tmp_path)
    assert _run(engine, tmp_path, fake, "2024-03-12") == {"status": "skipped"}  # 4 days late
    assert fake.calls == []
    engine2, fake2 = _setup(tmp_path / "b")
    assert _run(engine2, tmp_path / "b", fake2, "2024-03-11") == {"status": "sent"}  # 3 days
    assert len(fake2.calls) == 1


def test_week_without_a_valued_day_sends_nothing_and_is_not_retried(tmp_path: Path) -> None:
    engine, fake = _setup(tmp_path)
    assert _run(engine, tmp_path, fake, "2024-03-15") == {"status": "skipped"}  # no day in week
    assert fake.calls == []
    assert n.load_settings(engine).weekly_last == "2024-W11"


def test_archived_depot_gets_no_weekly_digest(tmp_path: Path) -> None:
    engine, fake = _setup(tmp_path)
    with engine.begin() as c:
        c.execute(text("UPDATE portfolio SET archived=1 WHERE id='g'"))
    assert _run(engine, tmp_path, fake, "2024-03-08") == {"status": "skipped"}
    assert fake.calls == []


def test_unselected_weekly_digest_and_weekday_setting(tmp_path: Path) -> None:
    engine, fake = _setup(tmp_path, events=["daily_summary"])
    assert _run(engine, tmp_path, fake, "2024-03-08") == {"status": "skipped"}
    assert fake.calls == []
    n.save_settings(engine, n.NotificationSettings(True, "42", ["weekly_digest"], weekly_weekday=3))
    assert _run(engine, tmp_path, fake, "2024-03-07") == {"status": "sent"}  # Thursday setting
    assert "Stand 07.03.2024" in json.loads(fake.calls[0][1])["text"]


def test_preview_toggle_and_settings_api(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    build(tmp_path, app.state.engine)
    client = TestClient(app)
    weekly = client.get("/api/notifications/preview", params={"kind": "weekly"}).json()
    daily = client.get("/api/notifications/preview").json()
    assert GOLDEN_DE in weekly["text"] and "Wochenbericht" not in daily["text"]
    assert weekly["text"].endswith("Simulation, keine Anlageberatung.")
    body = {"enabled": False, "chat_id": "", "events": ["weekly_digest"], "weekly_weekday": 3}
    out = client.put("/api/notifications", json=body).json()
    assert out["weekly_weekday"] == 3 and out["events"] == ["weekly_digest"]
    assert client.put("/api/notifications", json=body | {"weekly_weekday": 7}).status_code == 422
    n.save_settings(
        app.state.engine,
        n.NotificationSettings(
            False, "", ["weekly_digest"], weekly_weekday=3, weekly_last="2024-W10"
        ),
    )
    client.put("/api/notifications", json=body)
    assert n.load_settings(app.state.engine).weekly_last == "2024-W10"  # a save keeps it
