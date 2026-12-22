"""Scheduler tests: fake clock, fixture provider, no network."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.scheduler import Scheduler, last_due
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.ports import (
    Bar,
    CorporateAction,
    FxProvider,
    FxRate,
    InstrumentRef,
    ProviderCapabilities,
    ProviderError,
)
from foliosimlab.data.store import MarketStore
from foliosimlab.data.yahoo import YahooProvider, YahooRow
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.engine import AdvanceResult, Simulator

ISIN = "DE0007164600"  # SAP, part of the starter universe (EUR)
CAPS = ProviderCapabilities("fixture", False, True, False, False, "test")
NOW = datetime(2024, 1, 1, tzinfo=UTC)


@dataclass
class FixtureProvider:
    days: list[date]
    fail: bool = False
    calls: int = 0
    price: D = D("10.00")
    _caps: ProviderCapabilities = field(default=CAPS)

    def capabilities(self) -> ProviderCapabilities:
        return self._caps

    def instruments(self) -> list[InstrumentRef]:
        return []

    def bars(self, instrument_id: str, start: date, end: date) -> list[Bar]:
        self.calls += 1
        if self.fail:
            raise ProviderError("data.provider.network", "offline")
        return [
            Bar(instrument_id, d, self.price, None, None, "fixture", f"f:{d}")
            for d in self.days
            if start <= d <= end
        ]

    def corporate_actions(
        self, instrument_id: str, start: date, end: date
    ) -> list[CorporateAction]:
        return []


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Env:
    sched: Scheduler
    provider: FixtureProvider
    clock: Clock
    engine: Engine
    sim: Simulator
    store: MarketStore


def env(tmp_path: Path, now: datetime, portfolios: tuple[str, ...] = ("p",)) -> Env:
    app = create_app(tmp_path)
    days = [date(2024, 1, d) for d in (2, 3, 4, 5)]
    provider = FixtureProvider(days)
    clock = Clock(now)
    app.state.provider_factory = lambda: (provider, _no_fx())
    engine, store = app.state.engine, MarketStore(tmp_path)
    store.write_bars([Bar(ISIN, d, D("10.00"), None, None, "t", f"t:{d}") for d in days[:2]], NOW)
    ledger = LedgerService(engine)
    ledger.add_instrument(Instrument(ISIN, InstrumentType.STOCK, "EUR"))
    sim = Simulator(ledger, store, engine)
    cfg = SimConfig((ISIN,), date(2024, 1, 2), D("1000"))
    for p in portfolios:
        sim.create(p, p, cfg, NOW)
    sched = Scheduler(
        engine, tmp_path, app.state.provider_factory, app.state.update_progress, clock
    )
    return Env(sched, provider, clock, engine, sim, store)


class _NoFx:
    def capabilities(self) -> ProviderCapabilities:
        return CAPS

    def rates(self, base: str, quote: str, start: date, end: date) -> list[FxRate]:
        raise AssertionError("EUR-only instruments must not need FX")


def _no_fx() -> FxProvider:
    return _NoFx()


def at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2024, 1, day, hh, mm)


def test_last_due() -> None:
    assert last_due(at(5, 17), "18:00") == at(4, 18)
    assert last_due(at(5, 18), "18:00") == at(5, 18)


def test_daily_trigger_updates_data_and_advances(tmp_path: Path) -> None:
    e = env(tmp_path, at(4, 18, 5))
    e.sched.run("manual")  # yesterday's run is done; nothing missed
    e.clock.now = at(5, 17, 59)
    assert e.sched.tick() is False
    e.clock.now = at(5, 18)
    assert e.sched.tick() is True
    assert e.sched.tick() is False  # once per day
    run = e.sched.runs()[0]
    assert (run["trigger"], run["status"]) == ("daily", "ok")
    assert run["detail"]["portfolios"][0]["status"] == "ok"
    assert e.sim.last_day("p") == date(2024, 1, 5)  # data came from the provider, then advanced
    assert e.store.bar_dates(ISIN)[-1] == date(2024, 1, 5)


def test_missed_run_is_caught_up_at_start(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))  # app was closed at 18:00; no run recorded
    assert e.sched.tick(catch_up=True) is True
    assert e.sched.runs()[0]["trigger"] == "catchup"
    assert e.sched.tick(catch_up=True) is False  # already ok since the due time


def test_provider_failure_marks_failed_and_leaves_data(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    e.provider.fail = True
    assert e.sched.tick() is True
    run = e.sched.runs()[0]
    assert run["status"] == "failed"
    assert run["detail"]["data_errors"][0]["message_key"] == "data.provider.network"
    assert e.store.bar_dates(ISIN) == [date(2024, 1, 2), date(2024, 1, 3)]  # nothing invented
    assert e.sim.last_day("p") == date(2024, 1, 3)  # advanced only on existing data
    e.provider.fail = False
    assert e.sched.tick() is False  # periodic ticks do not hammer the provider
    assert e.sched.tick(catch_up=True) is True  # the next start retries
    assert e.sched.runs()[0]["status"] == "ok"


def test_one_failing_portfolio_does_not_stop_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e = env(tmp_path, at(5, 20), ("a", "b"))
    real = Simulator.advance

    def advance(self: Simulator, pid: str, to: date | None = None) -> AdvanceResult:
        if pid == "a":
            raise ValueError("boom")
        return real(self, pid, to)

    monkeypatch.setattr(Simulator, "advance", advance)
    e.sched.tick()
    run = e.sched.runs()[0]
    assert run["status"] == "failed"
    by_id = {p["portfolio_id"]: p for p in run["detail"]["portfolios"]}
    assert by_id["a"]["status"] == "failed" and "boom" in by_id["a"]["error"]
    assert by_id["b"]["status"] == "ok"
    assert e.sim.last_day("b") == date(2024, 1, 5)


def test_disabled_setting_blocks_runs_but_not_manual(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/settings/scheduler").json() == {"enabled": True, "run_time": "18:00"}
    body = {"enabled": False, "run_time": "07:30"}
    assert client.put("/api/settings/scheduler", json=body).json() == body
    assert e.sched.tick() is False and e.sched.tick(catch_up=True) is False
    assert e.sched.runs() == []
    assert e.sched.run("manual") is not None


def test_settings_validation(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path))
    assert client.put("/api/settings/scheduler", json={"run_time": "25:00"}).status_code == 422


def test_api_runs_and_manual_run(tmp_path: Path) -> None:
    import time

    app = create_app(tmp_path)
    provider = FixtureProvider([])
    app.state.provider_factory = lambda: (provider, _no_fx())
    client = TestClient(app)
    assert client.get("/api/scheduler/runs").json() == []
    assert client.post("/api/scheduler/run").status_code == 202
    for _ in range(100):
        runs = client.get("/api/scheduler/runs").json()
        if runs and runs[0]["status"] != "running":
            break
        time.sleep(0.05)
    assert runs[0]["trigger"] == "manual" and runs[0]["status"] == "ok"
    assert runs[0]["finished_at"] is not None


def test_interrupted_run_is_closed_on_start(tmp_path: Path) -> None:
    e = env(tmp_path, at(5, 20))
    with e.engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO scheduler_run (trigger, started_at, status) "
                "VALUES ('daily', 'x', 'running')"
            )
        )
    again = Scheduler(e.engine, tmp_path, e.sched.provider_factory, e.sched.progress, e.clock)
    assert again.runs()[0]["status"] == "failed"


def test_intraday_catch_up_does_not_simulate_the_running_day(tmp_path: Path) -> None:
    """#236: app start at 10:00 (live price 120), then the 18:00 run (close 90)."""
    zone = ZoneInfo("Europe/Berlin")
    e = env(tmp_path, at(5, 10), portfolios=())
    live = {"price": D("120")}

    def history(ticker: str, start: date, end: date) -> list[YahooRow]:
        rows = []
        for n, price in ((3, D("100")), (4, D("100")), (5, live["price"])):
            session_end = datetime(2024, 1, n, 17, 30, tzinfo=zone)
            if start <= date(2024, 1, n) <= end:
                rows.append(
                    YahooRow(date(2024, 1, n), price, price, D(1000), D(0), D(0),
                             "Europe/Berlin", session_end)
                )  # fmt: skip
        return rows

    e.sched.provider_factory = lambda: (
        YahooProvider(
            {ISIN: "SAP.DE"},
            history=history,
            sleep=lambda _: None,
            now=lambda: e.clock.now.replace(tzinfo=zone),
        ),
        _no_fx(),
    )
    weights = {"kind": "target_weights", "weights": {ISIN: "1"}}
    cfg = SimConfig((ISIN,), date(2024, 1, 5), D("10000"), strategy=weights)
    e.sim.create("p", "p", cfg, NOW)

    assert e.sched.tick(catch_up=True) is True
    run = e.sched.runs()[0]
    assert (run["status"], run["detail"]["data_errors"]) == ("ok", [])
    assert e.store.bar_dates(ISIN)[-1] == date(2024, 1, 4)
    assert e.sim.ledger.events("p") == []  # nothing simulated on the running day

    live["price"], e.clock.now = D("90"), at(5, 18)
    assert e.sched.tick() is True
    assert e.sim.last_day("p") == date(2024, 1, 5)
    assert e.store.price_as_of(ISIN, date(2024, 1, 5)).close == D("90")
    buys = [ev for ev in e.sim.ledger.events("p") if hasattr(ev, "price")]
    assert buys and all(ev.price == D("90") for ev in buys)
