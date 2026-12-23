"""#357: warnings about stale closes, manual prices, failed advances and runs without a refresh;
quiet days stay silent. Fake transport and clock, hand-computed expectations."""

import json
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from foliosimlab.app import notifications as n
from foliosimlab.app.server import create_app
from foliosimlab.core.events import Buy
from foliosimlab.data.ports import Bar
from foliosimlab.data.store import MANUAL

sys.path.insert(0, str(Path(__file__).parent))
from test_notifications import TOKEN, Fake  # noqa: E402
from test_scheduler import ISIN, at, env  # noqa: E402

NOW = datetime(2024, 1, 1, tzinfo=UTC)


def configure(
    tmp_path: Path,
    engine: Engine,
    events: Sequence[str] = ("daily_summary", "data_problem"),
    **kw: Any,
) -> None:
    n.save_token(tmp_path, TOKEN)
    n.save_settings(engine, n.NotificationSettings(True, "42", list(events), **kw))


def texts(fake: Fake) -> list[str]:
    return [json.loads(b)["text"] for _, b in fake.calls]


def held(tmp_path: Path, days: list[int], now=None, portfolios=("p",)):  # type: ignore[no-untyped-def]
    """An env whose depots hold SAP after a run with bars on the given January days."""
    e = env(tmp_path, now or at(3, 20), portfolios)
    e.provider.days = [date(2024, 1, d) for d in days]
    e.sched.run("manual")
    e.sim.ledger.record([Buy(portfolio_id=p, event_time=datetime(2024, 1, 2, 17, tzinfo=UTC),
                             instrument_id=ISIN, quantity=D(50), price=D(10), currency="EUR")
                         for p in portfolios])  # fmt: skip
    return e


def test_trading_days_are_weekdays() -> None:
    # Fri 2024-01-05 -> Mon 2024-01-08 is one trading day; Wed 3 -> Wed 10 is five.
    assert n.trading_days_between(date(2024, 1, 5), date(2024, 1, 8)) == 1
    assert n.trading_days_between(date(2024, 1, 3), date(2024, 1, 10)) == 5
    assert n.trading_days_between(date(2024, 1, 5), date(2024, 1, 5)) == 0


def test_stale_close_is_warned_by_instrument_name(tmp_path: Path) -> None:
    e = held(tmp_path, [2, 3])
    # last close Wed 2024-01-03; on Mon 2024-01-08 that is three trading days: not yet stale
    w = n.depot_warnings(e.engine, tmp_path, "p", date(2024, 1, 8), 3)
    assert not w
    # Tue 9th: four trading days > 3
    (p,) = n.depot_warnings(e.engine, tmp_path, "p", date(2024, 1, 9), 3).prices
    assert (p.kind, p.bar_date, p.age, p.name) == ("stale", date(2024, 1, 3), 4, "SAP")
    assert "SAP" in n.render_warnings(
        n.depot_warnings(e.engine, tmp_path, "p", date(2024, 1, 9), 3)
    )
    # the stale-days setting moves the line
    assert not n.depot_warnings(e.engine, tmp_path, "p", date(2024, 1, 9), 4)


def test_manual_price_is_warned_with_age(tmp_path: Path) -> None:
    e = held(tmp_path, [2, 3])
    e.store.write_bars([Bar(ISIN, date(2024, 1, 4), D("11.00"), None, None, MANUAL, "m")], NOW)
    (p,) = n.depot_warnings(e.engine, tmp_path, "p", date(2024, 1, 6), 3).prices
    assert (p.kind, p.bar_date, p.age) == ("manual", date(2024, 1, 4), 2)
    text = n.render_warnings(n.depot_warnings(e.engine, tmp_path, "p", date(2024, 1, 6), 3))
    assert "Manueller Kurs für SAP vom 04.01.2024 (2 Tage alt)" in text


def test_warning_on_quiet_day_sends_and_quiet_day_is_silent(tmp_path: Path) -> None:
    # flat closes: change 0 % is below the 1 % threshold
    e = held(tmp_path, [2, 3, 4, 5], at(5, 20))
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine)
    e.sched.run("manual")
    assert fake.calls == []
    assert e.sched.runs()[0]["detail"]["notification"] == {"status": "skipped"}
    # a manual price makes the same quiet day a warning day
    e.store.write_bars(
        [Bar(ISIN, date(2024, 1, 5), D("10.00"), None, None, MANUAL, "m")], datetime.now(UTC)
    )  # typed in after the provider's bar of the day
    detail = {"portfolios": [{"portfolio_id": "p", "status": "ok", "days": 1}], "decisions": 0}
    assert n.notify_run(e.engine, tmp_path, detail, "ok", "2024-01-05", fake) == {"status": "sent"}
    (body,) = texts(fake)
    assert "Warnung zu Depot „p“" in body and "Manueller Kurs für SAP" in body
    assert "Wert: " in body  # a warning makes the depot not quiet: its summary comes along


def test_loud_day_sends_summary_and_threshold_is_a_setting(tmp_path: Path) -> None:
    e = held(tmp_path, [2, 3])  # the depot is at Jan 3 with 50 shares at 10
    e.provider.days.append(date(2024, 1, 4))
    e.provider.price = D("10.50")  # +5 % on the depot's position (cash stays)
    e.clock.now = at(4, 20)
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine, events=["daily_summary"], quiet_pct=D(1000))
    e.sched.run("manual")
    assert fake.calls == []  # below a huge threshold
    configure(tmp_path, e.engine, events=["daily_summary"], quiet_pct=D("0.0001"))
    e.provider.days.append(date(2024, 1, 5))
    e.clock.now = at(5, 20)
    e.provider.price = D("11.00")
    e.sched.run("manual")
    (body,) = texts(fake)
    assert "Wert: " in body and "Veränderung zum" in body


def test_failed_advance_names_depot_and_reason(tmp_path: Path) -> None:
    detail = {
        "portfolios": [
            {"portfolio_id": "p", "status": "failed", "message_key": "sim.vorab_price_missing",
             "params": {"instrument_id": ISIN, "name": "SAP", "year": "2023"}},
        ],
    }  # fmt: skip
    (msg,) = n.build_messages(["data_problem"], detail, [], "de", names={"p": "Mein Depot"})
    assert "Fortschreibung für Depot „Mein Depot“ fehlgeschlagen: Die Simulation hält an" in msg
    assert "Jahresende 2023" in msg
    (en,) = n.build_messages(["data_problem"], detail, [], "en", names={"p": "Mein Depot"})
    assert 'Advancing failed for depot "Mein Depot": The simulation stops' in en


def test_run_without_any_refreshed_price_is_a_data_problem(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    e.provider.days = []  # the provider answers but delivers nothing
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine, events=["data_problem"])
    e.sched.run("manual")
    run = e.sched.runs()[0]
    assert run["status"] == "failed"  # never "ok"
    assert run["detail"]["refresh"] == {"held": [ISIN], "refreshed": []}
    assert {"scheduler.no_price_refreshed"} <= {
        x["message_key"] for x in run["detail"]["data_errors"]
    }
    assert any("kein Kurs eines gehaltenen Wertpapiers" in t for t in texts(fake))


def test_refreshed_run_is_ok(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    e.sched.run("manual")
    run = e.sched.runs()[0]
    assert run["status"] == "ok" and run["detail"]["refresh"]["refreshed"] == [ISIN]


def test_opt_out_depot_gets_no_warning(tmp_path: Path) -> None:
    e = env(tmp_path, at(9, 20), portfolios=("p", "q"))
    e.provider.days = [date(2024, 1, 2), date(2024, 1, 3)]
    fake = Fake()
    e.sched.notify_transport = fake
    configure(tmp_path, e.engine, events=["data_problem"], depots=["q"])
    e.sched.run("manual")
    for body in texts(fake):
        assert "Depot „q“" in body and "Depot „p“" not in body


def test_preview_and_api_reflect_settings(tmp_path: Path) -> None:
    e = held(tmp_path, [2, 3])
    configure(tmp_path, e.engine, quiet_pct=D(1), stale_days=3)
    stale = n.preview(e.engine, tmp_path, today=date(2024, 1, 9))
    assert "Warnung zu Depot „p“" in stale["text"] and len(stale["warnings"]) == 1
    n.save_settings(
        e.engine, n.NotificationSettings(True, "42", ["daily_summary", "data_problem"], None,
                                         D(1), 10)
    )  # fmt: skip
    assert "Warnung" not in n.preview(e.engine, tmp_path, today=date(2024, 1, 9))["text"]


def test_settings_api_validates_and_roundtrips(tmp_path: Path) -> None:
    c = TestClient(create_app(tmp_path))
    r = c.put("/api/notifications", json={"quiet_pct": "2.5", "stale_days": 5})
    assert r.status_code == 200 and (r.json()["quiet_pct"], r.json()["stale_days"]) == ("2.5", 5)
    assert c.put("/api/notifications", json={"stale_days": -1}).status_code == 422
    assert c.put("/api/notifications", json={"quiet_pct": "-1"}).status_code == 422
