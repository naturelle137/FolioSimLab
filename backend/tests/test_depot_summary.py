"""Depot summary read model and the Telegram message built from it (hand-computed examples)."""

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
from foliosimlab.core.events import Buy, Deposit, Sell
from foliosimlab.core.instruments import Instrument as CoreInstrument
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.money import Money
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.perf.depot_summary import depot_summary, next_savings
from foliosimlab.sim.config import OpeningPosition, SavingsPlan, SimConfig
from foliosimlab.sim.engine import Simulator

sys.path.insert(0, str(Path(__file__).parent))
from test_notifications import Fake, configure  # noqa: E402
from test_scheduler import at, env  # noqa: E402

NOW = datetime(2024, 3, 1, tzinfo=UTC)
PREV, DAY = date(2024, 3, 4), date(2024, 3, 5)  # Monday, Tuesday


def eur(v: str) -> Money:
    return Money(D(v), "EUR")


def _t(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 17, tzinfo=UTC)


def build(
    tmp_path: Path,
    engine: Engine,
    b_today: bool = True,
    plans: tuple[SavingsPlan, ...] | None = None,
) -> Simulator:
    """Hand-computed depot (see ``test_golden_figures``). Closes: A 10 -> 11, B 50 -> 48."""
    ledger, store = LedgerService(engine), MarketStore(tmp_path)
    master = InstrumentMaster(engine)
    for iid, name in (("A", "Alpha AG"), ("B", "Beta SE")):
        ledger.add_instrument(CoreInstrument(iid, InstrumentType.STOCK, "EUR"))
        master.upsert(Instrument(iid, name, "EUR", DataType.EQUITY))
    bars = [("A", PREV, "10"), ("A", DAY, "11"), ("B", PREV, "50")] + (
        [("B", DAY, "48")] if b_today else []
    )
    store.write_bars([Bar(i, d, D(c), None, None, "t", f"t:{i}:{d}") for i, d, c in bars], NOW)
    sim = Simulator(ledger, store, engine)
    cfg = SimConfig(("A", "B"), date(2024, 3, 1), D("1000"), savings_plans=plans)
    sim.create("p", "Mein Depot", cfg, NOW)
    ledger.record([Deposit(portfolio_id="p", event_time=_t(date(2024, 3, 1)), amount=eur("1000")),
                   Buy(portfolio_id="p", event_time=_t(PREV), instrument_id="A",
                       quantity=D(50), price=D(10), currency="EUR"),
                   Buy(portfolio_id="p", event_time=_t(PREV), instrument_id="B",
                       quantity=D(5), price=D(50), currency="EUR")])  # fmt: skip
    ledger.record([Deposit(portfolio_id="p", event_time=_t(DAY), amount=eur("100"),
                           causation_id="savings:1:2024-03"),
                   Buy(portfolio_id="p", event_time=_t(DAY), instrument_id="A",
                       quantity=D(5), price=D(11), currency="EUR")])  # fmt: skip
    with engine.begin() as c:
        for d, cash, pos in ((PREV, 250_00, 750_00), (DAY, 295_00, 845_00 if b_today else 855_00)):
            c.execute(text("INSERT INTO valuation_snapshot VALUES ('p',:d,:c,:v,:t,0)"),
                      {"d": d.isoformat(), "c": cash, "v": pos, "t": cash + pos})  # fmt: skip
        c.execute(text("UPDATE sim_portfolio SET last_day=:d"), {"d": DAY.isoformat()})
    return sim


def test_golden_figures(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build(tmp_path, app.state.engine)
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "p")
    # prev: A 50*10 + B 5*50 + cash 250 = 1000; today: A 55*11 + B 5*48 + cash 295 = 1140
    assert (s.day, s.previous_day, s.value, s.previous_value) == (DAY, PREV, D(1140), D(1000))
    assert (s.change, s.change_pct) == (D(40), D("0.04"))  # 1140 - 1000 - 100 saved
    assert (s.invested, s.since_start, s.since_start_pct) == (D(1100), D(40), D("0.0364"))
    assert (s.cost_basis, s.unrealised, s.unrealised_pct) == (D(805), D(40), D("0.0497"))
    # A: 605 - 500 - 55 bought = +50; B: 240 - 250 = -10
    assert [(m.name, m.impact) for m in s.movers] == [("Alpha AG", D(50)), ("Beta SE", D(-10))]
    assert s.stale == [] and s.unpriced == []


def test_missing_close_uses_the_last_close_with_its_age(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build(tmp_path, app.state.engine, b_today=False)
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "p")
    assert s.value == D(1150)  # B still at 50: 250
    assert [(x.name, x.bar_date, x.age_days) for x in s.stale] == [("Beta SE", PREV, 1)]
    assert [(m.name, m.impact) for m in s.movers] == [("Alpha AG", D(50))]
    text_ = n.render_depot(s, "de")
    assert "Letzter bekannter Schlusskurs verwendet: Beta SE vom 04.03.2024 (1 Tage alt)" in text_
    assert "Last known close used: Beta SE of 2024-03-04 (1 d old)" in n.render_depot(s, "en")


def test_no_close_at_all_is_unpriced_never_invented(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build(tmp_path, app.state.engine)
    MarketStore(tmp_path).retire("B")
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "p")
    assert s.value is None and s.unpriced == ["Beta SE"] and s.change is None
    assert "kein Kurs für: Beta SE" in n.render_depot(s, "de")


def test_as_of_ignores_later_data(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build(tmp_path, app.state.engine)
    MarketStore(tmp_path).write_bars(
        [Bar("A", date(2024, 3, 6), D("99"), None, None, "t", "t:late")], NOW
    )
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "p", PREV)
    assert (s.day, s.value, s.previous_day, s.change) == (PREV, D(1000), None, None)


def test_next_savings_plan_dates_amounts_and_pause() -> None:
    cfg = SimConfig(("A",), date(2024, 1, 1), D(0))
    plans = (SavingsPlan("1", "A", D("100"), 15, "2024-01"),
             SavingsPlan("2", "A", D("25"), 15, "2024-01"))  # fmt: skip
    ns = next_savings(cfg, plans, date(2024, 3, 5))
    assert (ns.status, ns.date, ns.amount) == ("scheduled", date(2024, 3, 15), D("125"))
    ns = next_savings(cfg, plans, date(2024, 3, 15))  # today's instalment is done
    assert (ns.date, ns.amount) == (date(2024, 4, 15), D("125"))
    paused = (SavingsPlan("1", "A", D("100"), 15, "2024-01", None, "2024-03", "2024-05"),)
    ns = next_savings(cfg, paused, date(2024, 3, 5))
    assert (ns.status, ns.paused_until) == ("paused", "2024-06")
    open_end = (SavingsPlan("1", "A", D("100"), 15, "2024-01", None, "2024-03"),)
    assert next_savings(cfg, open_end, date(2024, 3, 5)).paused_until is None
    ended = (SavingsPlan("1", "A", D("100"), 15, "2024-01", "2024-03"),)
    assert next_savings(cfg, ended, date(2024, 3, 20)).status == "none"
    single = SimConfig(("A",), date(2024, 1, 1), D(0), savings_amount=D("50"), savings_day=31)
    ns = next_savings(single, None, date(2024, 2, 5))
    assert (ns.date, ns.amount) == (date(2024, 2, 29), D("50"))  # clamped to the month end
    assert next_savings(cfg, None, date(2024, 2, 5)).status == "none"


def test_golden_message_german_and_english(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    plans = (SavingsPlan("1", "A", D("100"), 1, "2024-01"),)
    sim = build(tmp_path, app.state.engine, plans=plans)
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "p")
    assert n.render_depot(s, "de") == "\n".join(
        [
            "Depot „Mein Depot“ (Simulation) – Stand 05.03.2024",
            "Wert: 1.140,00 €",
            "Veränderung zum 04.03.2024: +40,00 € (+4,00 %)",
            "Seit Start: +40,00 € (+3,64 %)",
            "Unrealisierter Gewinn ggü. Einstand: +40,00 € (+4,97 %)",
            "Größte Bewegungen:",
            "- Alpha AG: +50,00 €",
            "- Beta SE: -10,00 €",
            "Nächster Sparplan: 01.04.2024, 100,00 €",
        ]
    )
    assert n.render_depot(s, "en") == "\n".join(
        [
            'Depot "Mein Depot" (simulation) as of 2024-03-05',
            "Value: €1,140.00",
            "Change vs. 2024-03-04: +€40.00 (+4.00 %)",
            "Since start: +€40.00 (+3.64 %)",
            "Unrealised gain vs. cost basis: +€40.00 (+4.97 %)",
            "Biggest movers:",
            "- Alpha AG: +€50.00",
            "- Beta SE: -€10.00",
            "Next savings plan: 2024-04-01, €100.00",
        ]
    )


def test_chunks_stay_within_the_telegram_limit() -> None:
    blocks = [f"Depot {i}\n" + "x" * 900 for i in range(20)] + ["y" * 6000]
    parts = n.chunk(blocks, "Simulation, keine Anlageberatung.")
    assert len(parts) > 1 and all(len(p) <= n.TELEGRAM_LIMIT for p in parts)
    assert parts[-1].endswith("Simulation, keine Anlageberatung.")
    assert n.chunk([], "f") == []


# -- scheduler: silent unless a depot advanced -------------------------------------------------
def _sent(fake: Fake) -> list[str]:
    return [json.loads(b)["text"] for _, b in fake.calls]


def test_daily_message_has_value_and_name_per_depot(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20), portfolios=("p", "q"))
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine, events=["daily_summary"])
    e.sched.run("manual")
    (msg,) = _sent(fake)
    assert msg.count("Wert: ") == 2 and "von" not in msg.split("\n")[0]
    assert "Depot „p“" in msg and "Depot „q“" in msg
    assert msg.rstrip().endswith("Simulation, keine Anlageberatung.")
    n.save_settings(e.engine, n.NotificationSettings(True, "42", ["daily_summary"], ["q"], D(0)))
    fake.calls.clear()
    e.clock.now = at(6, 20)
    e.provider.days.append(date(2024, 1, 6))
    e.sched.run("manual")
    (msg,) = _sent(fake)
    assert "Depot „q“" in msg and "Depot „p“" not in msg


def test_silent_when_no_depot_advanced_or_no_portfolio(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine, events=["daily_summary"])
    e.sched.run("manual")
    assert len(fake.calls) == 1
    e.sched.run("manual")  # weekend / holiday: no new close, nothing advances
    assert len(fake.calls) == 1
    assert e.sched.runs()[0]["detail"]["notification"] == {"status": "skipped"}
    empty = env(tmp_path / "none", at(5, 20), portfolios=())
    fake2 = Fake()
    empty.sched.notify_transport = fake2
    configure(tmp_path / "none", empty.engine, events=["daily_summary"])
    empty.sched.run("manual")
    assert fake2.calls == []


# -- API / MCP -----------------------------------------------------------------------------------
def test_preview_matches_the_test_message_and_mcp(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    build(tmp_path, app.state.engine, plans=(SavingsPlan("1", "A", D("100"), 1, "2024-01"),))
    fake = Fake()
    app.state.scheduler.notify_transport = fake
    n.save_token(tmp_path, "123456789:ABCdefGhIJKlmNoPQRsTUVwxyz0123456789")
    n.save_settings(app.state.engine, n.NotificationSettings(False, "42"))
    with TestClient(app) as client:
        preview = client.get("/api/notifications/preview").json()
        assert preview["summaries"][0]["movers"][0]["name"] == "Alpha AG"
        assert preview["summaries"][0]["value"] == "1140.00"
        assert preview["text"].endswith("Simulation, keine Anlageberatung.")
        assert client.post("/api/notifications/test").json() == {"status": "sent"}
        assert _sent(fake) == preview["messages"]
        from foliosimlab.mcp.server import make_mcp  # noqa: PLC0415

        tools = {t.name for t in __import__("asyncio").run(make_mcp(app).list_tools())}
        assert {"notification_preview", "depot_summary"} <= tools


def build_gain(tmp_path: Path, engine: Engine, taken_over: bool = False) -> Simulator:
    """Hand-computed depot for the start screen: 1000 A bought at 10 on 2023-12-29.

    Closes of A: 2023-12-29 10, 2024-02-27 11, 2024-03-05 15; no flows after the purchase.
    """
    ledger, store = LedgerService(engine), MarketStore(tmp_path)
    ledger.add_instrument(CoreInstrument("A", InstrumentType.STOCK, "EUR"))
    InstrumentMaster(engine).upsert(Instrument("A", "Alpha AG", "EUR", DataType.EQUITY))
    closes = [(date(2023, 12, 29), "10"), (date(2024, 2, 27), "11"), (DAY, "15")]
    store.write_bars([Bar("A", d, D(c), None, None, "t", f"t:A:{d}") for d, c in closes], NOW)
    # The take-over is only marked in the config; its events are the same as a purchase here.
    opening = (OpeningPosition("A", D(1000), D(10), None),) if taken_over else ()
    cfg = SimConfig(("A",), date(2023, 12, 29), D(0), opening_positions=opening)
    sim = Simulator(ledger, store, engine)
    sim.create("g", "Echtes Depot", cfg, NOW)
    first = _t(date(2023, 12, 29))
    ledger.record([Deposit(portfolio_id="g", event_time=first, amount=eur("10000")),
                   Buy(portfolio_id="g", event_time=first, instrument_id="A",
                       quantity=D(1000), price=D(10), currency="EUR")])  # fmt: skip
    with engine.begin() as c:
        for d, pos in closes:
            c.execute(text("INSERT INTO valuation_snapshot VALUES ('g',:d,0,:v,:v,0)"),
                      {"d": d.isoformat(), "v": int(D(pos) * 1000 * 100)})  # fmt: skip
        c.execute(text("UPDATE sim_portfolio SET last_day=:d"), {"d": DAY.isoformat()})
    return sim


def test_week_ytd_tax_if_sold_and_allowance(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build_gain(tmp_path, app.state.engine, taken_over=True)
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "g")
    assert s.kind == "real" and s.value == D(15000)
    assert n.render_depot(s, "de").startswith("Depot „Echtes Depot“ (Echtdepot) – Stand ")
    assert n.render_depot(s, "en").startswith('Depot "Echtes Depot" (real depot) as of ')
    # week: base 2024-02-27 (11 000); ytd: base 2023-12-29 (10 000); no flows in between
    assert (s.week_change, s.week_change_pct) == (D(4000), D("0.3636"))
    assert (s.ytd_change, s.ytd_change_pct) == (D(5000), D("0.5"))
    assert (s.unrealised, s.unrealised_pct) == (D(5000), D("0.5"))
    # sale: gain 15 000 - 10 000 = 5 000, less the order fee 1.00 (§ 20 Abs. 4 EStG) = 4 999;
    # less the allowance 1 000 (§ 20 Abs. 9 EStG) = 3 999; KapESt 25 % = 999.75;
    # Soli 5.5 % of 999.75 = 54.98625 -> 54.99; no church tax. Net 15 000 - 1 - 1 054.74.
    t = s.tax_if_sold
    assert t is not None and t.status == "ok" and t.estimate
    assert (t.fees, t.tax, t.net_value) == (D("1.00"), D("1054.74"), D("13944.26"))
    # The allowance counts the booked income (no sale yet): nothing used.
    assert s.allowance is not None
    assert (s.allowance.year, s.allowance.total, s.allowance.used, s.allowance.left) == (
        2024, D(1000), D(0), D(1000)
    )  # fmt: skip


def test_allowance_used_by_a_sale_this_year(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build_gain(tmp_path, app.state.engine)
    LedgerService(app.state.engine).record(
        [Sell(portfolio_id="g", event_time=_t(DAY), instrument_id="A", quantity=D(100),
              price=D(15), currency="EUR")]
    )  # fmt: skip
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "g")
    # realised 100 * (15 - 10) = 500 of the 1 000 allowance (no fee booked in this ledger)
    assert s.allowance is not None and s.kind == "simulation"
    assert (s.allowance.used, s.allowance.left) == (D(500), D(500))


def test_simulation_kind_and_no_base_day_gives_no_week_figure(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build(tmp_path, app.state.engine)  # first snapshot 2024-03-04: no day <= 2024-02-27
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "p")
    assert s.kind == "simulation"
    assert (s.week_change, s.week_change_pct, s.ytd_change) == (None, None, None)


def test_expected_dividends_trailing_12_months_split_adjusted(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    sim = build_gain(tmp_path, app.state.engine)
    actions = [
        CorporateAction("A", date(2023, 6, 1), CorporateActionKind.DIVIDEND, D("2"), "t", "d1"),
        CorporateAction("A", date(2023, 3, 1), CorporateActionKind.DIVIDEND, D("9"), "t", "d0"),
        CorporateAction("A", date(2024, 1, 10), CorporateActionKind.SPLIT, D(2), "t", "s1"),
        CorporateAction("A", date(2024, 2, 1), CorporateActionKind.DIVIDEND, D("0.5"), "t", "d2"),
    ]
    MarketStore(tmp_path).write_actions(actions, NOW)
    s = depot_summary(app.state.engine, MarketStore(tmp_path), sim, "g")
    # window 2023-03-05..2024-03-05: the 9 of 2023-03-01 is out; 2.00 before the 2:1 split is
    # 1.00 per share today; plus 0.50 = 1.50 per share; times the 1000 held (no split booked)
    assert s.dividends is not None
    assert (s.dividends.received_net, s.dividends.expected_12m) == (D(0), D(1500))


def test_summary_endpoint_returns_the_start_screen_figures(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    build_gain(tmp_path, app.state.engine, taken_over=True)
    with TestClient(app) as client:
        body = client.get("/api/portfolios/g/summary").json()
        assert client.get("/api/portfolios/nope/summary").status_code == 404
    assert (body["kind"], body["value"], body["week_change"]) == ("real", "15000.00", "4000.00")
    assert body["tax_if_sold"]["net_value"] == "13944.26"
    assert body["allowance"]["left"] == "1000.00" and body["dividends"]["year"] == 2024
