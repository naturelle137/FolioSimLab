"""Dividend and corporate-action notices of real depots (#377), through the real scheduler path.

Hand-computed figures (fee 1.00 per order, 2021 allowance 801 EUR, § 20 Abs. 9 EStG):
* 1500 at 10 -> (1500 - 1) / 10 = 149.9 sh; dividend 0.50 = 74.95 gross; US withholding 15 %
  (DBA USA Art. 10) = 11.2425 -> 11.24, creditable the same (§ 32d Abs. 5 EStG); net 63.71;
  no tax, the allowance covers the 74.95: used 74.95, left 726.05.
* 10000 -> 999.9 sh; dividend 2.00 = 1999.80; base 1198.80; KapESt 299.70, Soli 16.4835 -> 16.48;
  net 1683.62; allowance used 801.00, left 0.00.
* 1000 -> 99.9 sh, cost 1000.00; 2:1 split -> 199.8 sh, cost 1000.00; spin-off 0.5 child per share,
  cost share 0.2 -> 99.9 child, cost 200.00, parent cost 800.00.
"""

import sys
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app import notifications as n
from foliosimlab.app.event_notices import collect
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind
from foliosimlab.sim.config import OpeningPosition, SimConfig
from test_sim import NOW, World, action, bars, world

sys.path.insert(0, str(Path(__file__).parent))
from test_corporate_actions import act, sim_world  # noqa: E402
from test_notifications import Fake, configure  # noqa: E402

STRATEGY = {"kind": "target_weights", "weights": {"S": "1"}}


def real(w: World) -> None:
    with w.engine.begin() as c:
        c.execute(text("UPDATE portfolio SET kind='real'"))


def run_day(w: World, tmp_path: Path, fake: Fake, minimum: str | None = None) -> list[str]:
    """One scheduler step: advance every depot and send the message of that run."""
    sched = Scheduler(w.engine, tmp_path, lambda: None, None)  # type: ignore[arg-type, return-value]
    detail: dict[str, Any] = {"data_errors": [], "portfolios": []}
    sched._advance_all(detail)
    res = n.notify_run(w.engine, tmp_path, detail, "ok", "2021-03-01", fake)
    assert res["status"] in ("sent", "skipped")
    return [json_text(c) for c in fake.calls]


def json_text(call: tuple[str, bytes]) -> str:
    import json

    return str(json.loads(call[1])["text"])


def dividend_world(
    tmp_path: Path, capital: str, value: str, country: str | None, minimum: str | None = None
) -> World:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("S", InstrumentType.STOCK, "EUR", dividend_country=country))
    bars(w, "S", {date(2021, 1, 4): "10.00", date(2021, 2, 4): "10.00"})
    action(w, "S", date(2021, 2, 4), CorporateActionKind.DIVIDEND, value)
    cfg = SimConfig(
        ("S",), date(2021, 1, 1), D(capital), strategy=STRATEGY,
        reinvest_min_amount=None if minimum is None else D(minimum),
    )  # fmt: skip
    w.sim.create("p", "Mein Echtdepot", cfg, NOW, kind="real")
    configure(tmp_path, w.engine, events=[n.DCA])
    return w


def booked_message(w: World, tmp_path: Path) -> str:
    """The notice of a dividend booked as an estimate (simulated, then marked as the real depot):
    what a real depot shows for one that cannot be turned into an expected one (#401)."""
    with w.engine.begin() as c:
        c.execute(text("UPDATE portfolio SET kind='simulation'"))
    w.sim.advance("p")
    real(w)
    (notice,) = collect(w.engine, tmp_path, "p")
    return n.render_notice(notice, "de")


def test_an_expected_dividend_is_announced_as_such(tmp_path: Path) -> None:
    w = dividend_world(tmp_path, "1500", "0.50", "US")
    (msg,) = run_day(w, tmp_path, Fake())
    assert "Dividende S: erwartet, noch nicht bestätigt" in msg
    assert "Brutto: 74,95 €" in msg and "Ausländische Quellensteuer: 11,24 €" in msg
    assert "Netto: 63,71 €" in msg and "Gebucht wird erst" in msg
    assert "Wieder angelegt" not in msg and "Ausgezahlt" not in msg
    assert msg.endswith("Simulation, keine Anlageberatung.")


def test_dividend_with_withholding_reinvested(tmp_path: Path) -> None:
    w = dividend_world(tmp_path, "1500", "0.50", "US")
    msg = booked_message(w, tmp_path)
    assert "Dividende" in msg and "Brutto: 74,95 €" in msg
    assert "Ausländische Quellensteuer: 11,24 € (anrechenbar: 11,24 €)" in msg
    assert "Kapitalertragsteuer 0,00 €, Soli 0,00 €, Kirchensteuer 0,00 €" in msg
    assert "Netto: 63,71 €" in msg
    assert "Sparer-Pauschbetrag dadurch genutzt: 74,95 €; übrig 2021: 726,05 €" in msg
    assert "Wieder angelegt: 63,71 €" in msg and "Ausgezahlt" not in msg
    assert "geschätzt" not in msg


def test_dividend_below_reinvest_minimum_is_paid_out_with_the_rule(tmp_path: Path) -> None:
    w = dividend_world(tmp_path, "1500", "0.50", "US", minimum="100")
    msg = booked_message(w, tmp_path)
    assert "Ausgezahlt: 63,71 €" in msg and "Wieder angelegt" not in msg
    assert "Regel: Netto unter dem Mindestbetrag von 100,00 €, stattdessen ausgezahlt" in msg


def test_dividend_with_tax_and_paid_out(tmp_path: Path) -> None:
    w = dividend_world(tmp_path, "10000", "2.00", None, minimum="99999")
    msg = booked_message(w, tmp_path)
    assert "Brutto: 1.999,80 €" in msg
    assert "Kapitalertragsteuer 299,70 €, Soli 16,48 €, Kirchensteuer 0,00 €" in msg
    assert "Netto: 1.683,62 €" in msg
    assert "genutzt: 801,00 €; übrig 2021: 0,00 €" in msg


def test_taken_over_lots_mark_the_tax_as_estimated(tmp_path: Path) -> None:
    w = world(tmp_path)
    bars(w, "S", {date(2021, 1, 4): "10.00", date(2021, 2, 4): "10.00"})
    action(w, "S", date(2021, 2, 4), CorporateActionKind.DIVIDEND, "0.50")
    cfg = SimConfig(
        ("S",), date(2021, 1, 1), D(0), strategy=STRATEGY,
        opening_positions=(OpeningPosition("S", D(100), D(10), None),),
    )  # fmt: skip
    w.sim.create("p", "Depot", cfg, NOW)  # a taken-over depot is real by default
    configure(tmp_path, w.engine, events=[n.DCA])
    msgs = run_day(w, tmp_path, Fake())
    text_ = "\n".join(msgs)
    assert "Brutto: 50,00 €" in text_ and "(geschätzt)" in text_


def test_simulation_depot_gets_no_notice_and_a_quiet_day_none(tmp_path: Path) -> None:
    w = dividend_world(tmp_path, "1500", "0.50", "US")
    with w.engine.begin() as c:
        c.execute(text("UPDATE portfolio SET kind='simulation'"))
    assert run_day(w, tmp_path, Fake()) == []  # a simulation gets no notice
    w2 = dividend_world(tmp_path / "x", "1500", "0.50", "US")
    assert len(run_day(w2, tmp_path / "x", Fake())) == 1
    assert run_day(w2, tmp_path / "x", Fake()) == []  # a day without such an event: no message


def test_split_and_spin_off_show_lots_before_and_after(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [
        act(CorporateActionKind.SPLIT, date(2024, 2, 5), "2"),
        act(CorporateActionKind.SPIN_OFF, date(2024, 3, 4), "0.5",
            child_instrument_id="C", cost_share=D("0.2")),
    ])  # fmt: skip
    real(w)
    configure(tmp_path, w.engine, events=[n.DCA])
    msgs = "\n".join(run_day(w, tmp_path, Fake()))
    assert "Aktiensplit" in msgs and "Verhältnis 2:1" in msgs
    assert "99,9 Stück, Einstand 1.000,00 €" in msgs and "199,8 Stück, Einstand 1.000,00 €" in msgs
    # after the split 199.8 sh cost 1000.00; spin-off 0.5 x 199.8 = 99.9 child, 20 % of 1000 = 200
    assert "Abspaltung von" in msgs and "- 04.01.2024: 99,9 Stück, Einstand 200,00 €" in msgs
    assert "199,8 Stück, Einstand 800,00 €" in msgs
    assert "20,00 % der Anschaffungskosten" in msgs


def test_refused_action_is_flagged_not_modelled(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [act(CorporateActionKind.SPIN_OFF, date(2024, 2, 5), "0.5",
                                 child_instrument_id="C")])  # fmt: skip
    real(w)
    configure(tmp_path, w.engine, events=[n.DCA])
    (msg,) = run_day(w, tmp_path, Fake())
    assert "Abspaltung bei" in msg and "nicht modelliert (Daten unvollständig)" in msg
    assert "spin_off" not in msg


def test_english_and_split_at_4096(tmp_path: Path) -> None:
    w = dividend_world(tmp_path, "1500", "0.50", "US")
    notices = collect(w.engine, tmp_path, "p")
    assert notices == []  # nothing simulated yet
    w.sim.advance("p")
    (due,) = collect(w.engine, tmp_path, "p")
    assert due.expected and "expected, not yet confirmed" in n.render_notice(due, "en")
    w2 = dividend_world(tmp_path / "x", "1500", "0.50", "US")
    booked_message(w2, tmp_path / "x")
    (notice,) = collect(w2.engine, tmp_path / "x", "p")
    assert notice.net == D("63.71")
    en = n.render_notice(notice, "en")
    assert "Gross: €74.95" in en and "creditable: €11.24" in en
    blocks = n.render_notice_blocks("Big", [notice] * 40, "de")
    parts = n.chunk(blocks, "Simulation, keine Anlageberatung.")
    assert len(parts) > 1 and all(len(p) <= n.TELEGRAM_LIMIT for p in parts)


def test_preview_api_page_endpoint_and_default_on(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    assert n.DCA in n.load_settings(app.state.engine).events
    with TestClient(app) as client:
        assert client.get("/api/portfolios/nope/event-notices").status_code == 404
        body = client.get("/api/notifications/preview").json()
        assert body["notices"] == {}
        out = client.put("/api/notifications", json={"events": [n.DCA]}).json()
        assert out["events"] == [n.DCA]


def test_reverse_split_is_named_as_such(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [act(CorporateActionKind.SPLIT, date(2024, 2, 5), "0.1")])
    real(w)
    configure(tmp_path, w.engine, events=[n.DCA])
    (msg,) = run_day(w, tmp_path, Fake())
    # 99.9 sh / 10 = 9.99 sh, the cost basis stays 1000.00
    assert "Aktienzusammenlegung S, Verhältnis 1:10" in msg
    assert "99,9 Stück, Einstand 1.000,00 €" in msg and "9,99 Stück, Einstand 1.000,00 €" in msg


def test_page_notice_in_performance_and_endpoint_for_real_depots_only(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    from foliosimlab.app.ledger_service import LedgerService
    from foliosimlab.data.store import MarketStore
    from foliosimlab.sim.engine import Simulator

    ledger = LedgerService(app.state.engine)
    ledger.add_instrument(Instrument("S", InstrumentType.STOCK, "EUR", dividend_country="US"))
    store = MarketStore(tmp_path)
    store.write_bars(
        [
            Bar("S", d, D("10.00"), None, None, "t", f"t:{d}")
            for d in (date(2021, 1, 4), date(2021, 2, 4))
        ],
        NOW,
    )
    store.write_actions(
        [
            CorporateAction(
                "S", date(2021, 2, 4), CorporateActionKind.DIVIDEND, D("0.50"), "t", "t:d"
            )
        ],
        NOW,
    )
    sim = Simulator(ledger, store, app.state.engine)
    sim.create("p", "Echt", SimConfig(("S",), date(2021, 1, 1), D("1500"), strategy=STRATEGY), NOW,
               kind="real")  # fmt: skip
    sim.create("q", "Sim", SimConfig(("S",), date(2021, 1, 1), D("1500"), strategy=STRATEGY), NOW,
               kind="simulation")  # fmt: skip
    sim.advance("p")
    sim.advance("q")
    with TestClient(app) as client:
        page = client.get("/api/portfolios/p/performance?net_values=false").json()
        (notice,) = page["event_notices"]
        assert (notice["kind"], notice["gross"], notice["net"], notice["day"]) == (
            "dividend", "74.95", "63.71", "2021-02-04",
        )  # fmt: skip
        assert client.get("/api/portfolios/p/event-notices").json() == page["event_notices"]
        assert (
            client.get("/api/portfolios/q/performance?net_values=false").json()["event_notices"]
            == []
        )
