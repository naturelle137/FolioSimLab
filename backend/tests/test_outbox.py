"""Short outages (#417): same-day retry and late delivery, with a fake clock and fake transports."""

import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app import notifications as n
from foliosimlab.app import outbox
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.instruments import Instrument as Listed
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar, ProviderError
from foliosimlab.data.ports import InstrumentType as ListedType
from foliosimlab.data.store import MarketStore
from foliosimlab.data.universe import load_universe
from foliosimlab.data.update import update_all
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.engine import Simulator

sys.path.insert(0, str(Path(__file__).parent))
from test_scheduler import CAPS, ISIN, NOW, Env, FixtureProvider, _no_fx, at, env  # noqa: E402

TOKEN = "123456789:ABCdefGhIJKlmNoPQRsTUVwxyz0123456789"
OTHER = "DE0007236101"  # Siemens, starter universe (EUR)


class Telegram:
    """Records accepted texts; ``down``: unreachable; ``answers``: HTTP answers used first."""

    def __init__(self) -> None:
        self.down = False
        self.answers: list[tuple[int, bytes]] = []
        self.texts: list[str] = []
        self.requests = 0

    def __call__(self, url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        self.requests += 1
        if self.down:
            raise OSError(f"cannot reach {url}")
        status, answer = self.answers.pop(0) if self.answers else (200, b"{}")
        if status == 200:
            self.texts.append(json.loads(body)["text"])
        return status, answer


@dataclass
class Picky(FixtureProvider):
    """Fails per instrument; counts the requests per instrument."""

    down: set[str] = field(default_factory=set)
    asked: list[str] = field(default_factory=list)

    def bars(self, instrument_id, start, end):  # type: ignore[no-untyped-def]
        self.asked.append(instrument_id)
        if instrument_id in self.down:
            raise ProviderError("data.provider.network", "offline")
        return super().bars(instrument_id, start, end)


def setup(tmp_path: Path, now: datetime, events=None):  # type: ignore[no-untyped-def]
    e = env(tmp_path, now)
    bot = Telegram()
    e.sched.notify_transport = bot
    n.save_token(tmp_path, TOKEN)
    n.save_settings(
        e.engine,
        n.NotificationSettings(True, "42", events or list(n.EVENTS), None, D(0), weekly_weekday=6),
    )
    return e, bot


@pytest.fixture(autouse=True)
def _network_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # The fixture provider speaks "data.provider.network"; the real adapters "data.error.network".
    from foliosimlab.app import scheduler

    monkeypatch.setattr(scheduler, "RETRYABLE", {"data.provider.network"})


def propose_once(e: Env) -> None:
    """The next run raises one concentration proposal, as a real depot would."""
    original = e.sched._concentration_proposals

    def raise_proposal(detail, today):  # type: ignore[no-untyped-def]
        original(detail, today)
        payload = {"name": "SAP", "weight": "0.5", "threshold": "0.3"}
        detail["advisory_proposals"].append(
            {"portfolio_id": "p", "kind": "concentration_proposal", "payload": payload}
        )
        e.sched._concentration_proposals = original  # type: ignore[method-assign]

    e.sched._concentration_proposals = raise_proposal  # type: ignore[method-assign]


PROPOSAL = "Offener Konzentrationsvorschlag"


def pass_time(e: Env, minutes: int, step: int = 1) -> None:
    for _ in range(0, minutes, step):
        e.clock.now += timedelta(minutes=step)
        e.sched.tick()


def restart(e: Env, tmp_path: Path) -> Scheduler:
    sched = Scheduler(e.engine, tmp_path, e.sched.provider_factory, e.sched.progress, e.clock)
    sched.notify_transport = e.sched.notify_transport
    return sched


def test_outage_then_recovery_sends_one_message_without_data_problem(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(5, 18))
    e.provider.fail = bot.down = True
    propose_once(e)
    assert e.sched.tick()
    first = e.sched.runs()[0]
    assert first["status"] == "failed" and first["detail"]["unreachable"] == [ISIN]
    assert first["detail"]["notification"]["status"] == "failed"
    pass_time(e, 3)
    e.provider.fail = False  # prices are back before Telegram is
    pass_time(e, 3)
    retry = e.sched.runs()[0]
    assert retry["trigger"] == "retry" and retry["status"] == "ok"
    bot.down = False
    pass_time(e, 30)
    late, today = bot.texts  # what still waited, then the retry's own summary
    assert late.startswith("Nachträglich zugestellt: Meldung zum Lauf vom 05.01.2024.")
    assert late.count(PROPOSAL) == 1  # raised by the failed run, not lost
    message = f"{late}\n{today}"
    assert "Datenproblem" not in message
    assert message.count("Wert: ") == 1 and "Stand 05.01.2024" in today  # newest summary only
    history = e.sched.runs()
    assert [r["trigger"] for r in history] == ["retry", "daily"]
    assert history[1]["detail"]["notification"]["delivered_at"]
    pass_time(e, 60)
    assert len(bot.texts) == 2 and len(e.sched.runs()) == 2


def test_retries_are_few_with_growing_pauses_and_one_data_problem(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(4, 18))
    e.provider.fail = True
    e.sched.tick()
    pass_time(e, 600)
    runs = list(reversed(e.sched.runs()))
    started = [datetime.fromisoformat(r["started_at"]) for r in runs]
    assert [(b - a) / timedelta(minutes=1) for a, b in zip(started, started[1:], strict=False)] == [
        5,
        15,
        45,
        120,
    ]
    assert e.provider.calls == 5
    assert sum("Datenproblem" in t for t in bot.texts) == 1
    assert len(bot.texts) == 1  # retries repeat neither warnings nor the problem


def test_working_instrument_is_not_asked_again(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(5, 18))
    provider = Picky(e.provider.days, down={OTHER})
    e.sched.provider_factory = lambda: (provider, _no_fx())
    e.sim.ledger.add_instrument(Instrument(OTHER, InstrumentType.STOCK, "EUR"))
    e.store.write_bars(
        [Bar(OTHER, d, D(20), None, None, "t", f"o:{d}") for d in e.provider.days], NOW
    )
    e.sim.create("q", "q", SimConfig((OTHER,), e.provider.days[0], D(1000)), NOW)
    e.sched.tick()
    assert sorted(provider.asked) == sorted([ISIN, OTHER])
    provider.asked.clear()
    pass_time(e, 5)
    assert provider.asked == [OTHER]
    provider.down.clear()
    provider.asked.clear()
    pass_time(e, 20)
    assert provider.asked == [OTHER]
    assert e.sched.runs()[0]["status"] == "ok"  # what arrived at the first attempt counts


def test_outage_across_restart_is_delivered_exactly_once(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(5, 18))
    bot.down = True
    e.sched.tick()
    assert outbox.load(e.engine)["entries"]
    bot.down = False
    e.clock.now = at(6, 9)
    sched = restart(e, tmp_path)
    assert sched.tick(catch_up=True) is False  # the run itself was fine
    (message,) = bot.texts
    assert message.startswith("Nachträglich zugestellt: Meldung zum Lauf vom 05.01.2024.")
    assert "Wert: " in message and message.endswith("keine Anlageberatung.")
    restart(e, tmp_path).tick(catch_up=True)
    sched.tick()
    assert len(bot.texts) == 1 and outbox.load(e.engine)["entries"] == []


def test_partial_delivery_sends_only_the_missing_message(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(5, 18))
    settings = n.load_settings(e.engine)
    settings.weekly_weekday = 4  # Friday: daily message and weekly digest in one run
    n.save_settings(e.engine, settings)
    bot.answers = [(200, b"{}"), (502, b"")]
    e.sched.tick()
    assert len(bot.texts) == 1 and "Wochenbericht" not in bot.texts[0]
    assert e.sched.runs()[0]["detail"]["notification"]["pending"] == 1
    pass_time(e, 10)
    assert len(bot.texts) == 2 and "Wochenbericht" in bot.texts[1]
    assert bot.texts[1].startswith("Nachträglich zugestellt")


@pytest.mark.parametrize("status", [400, 401, 403])
def test_refused_request_is_not_repeated_until_a_run_or_new_settings(
    tmp_path: Path, status: int
) -> None:
    e, bot = setup(tmp_path, at(4, 18))
    bot.answers = [(status, b"{}")] * 2
    e.sched.tick()
    assert bot.requests == 1
    pass_time(e, 600, 10)
    assert bot.requests == 1
    assert e.sched.runs()[0]["detail"]["notification"]["http_status"] == status
    e.clock.now = at(5, 18)
    e.sched.tick()  # the next run tries once
    assert bot.requests == 2
    pass_time(e, 60)
    assert bot.requests == 2
    client = TestClient(create_app(tmp_path))
    assert client.put("/api/notifications", json={"enabled": True, "chat_id": "43"}).is_success
    pass_time(e, 1)
    assert bot.texts and outbox.load(e.engine)["entries"] == []


def test_too_many_requests_waits_retry_after(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(5, 18))
    bot.answers = [(429, b'{"parameters": {"retry_after": 1800}}')]
    e.sched.tick()
    pass_time(e, 29)
    restart(e, tmp_path).tick(catch_up=True)
    e.sched.run("manual")
    assert bot.requests == 1
    pass_time(e, 2)
    assert bot.texts and outbox.load(e.engine)["entries"] == []


def test_two_failed_days_keep_events_and_one_data_problem(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(4, 18))
    e.provider.fail = bot.down = True
    propose_once(e)
    e.sched.tick()
    pass_time(e, 300, 5)
    e.clock.now = at(5, 18)
    e.sched.tick()
    pass_time(e, 300, 5)
    assert len(e.sched.runs()) == 10
    bot.down = False
    pass_time(e, 20)
    text = "\n\n".join(bot.texts)
    assert text.count("bei der Aktualisierung") == 1  # one outage, one data problem
    assert text.count(PROPOSAL) == 1  # raised on day one, still there
    assert "Lauf vom 04.01.2024" in text
    assert text.count("Wert: ") <= 1


def test_newer_summary_replaces_the_waiting_one(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(4, 18), events=["daily_summary", "new_decision"])
    e.provider.days = e.provider.days[:3]
    bot.down = True
    propose_once(e)
    e.sched.tick()
    e.provider.days.append(at(5, 0).date())
    e.clock.now = at(5, 18)
    e.sched.tick()
    bot.down = False
    pass_time(e, 20)
    text = "\n\n".join(bot.texts)
    assert "Stand 05.01.2024" in text and "Stand 04.01.2024" not in text
    assert PROPOSAL in text


def test_switching_off_forgets_what_waits(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(5, 18))
    bot.down = True
    e.sched.tick()
    client = TestClient(create_app(tmp_path))
    assert client.put("/api/notifications", json={"enabled": False}).is_success
    assert outbox.load(e.engine)["entries"] == []


def test_no_token_or_message_text_in_logs(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    e, bot = setup(tmp_path, at(5, 18))
    bot.down = True
    e.sched.tick()
    pass_time(e, 30)
    bot.down = False
    pass_time(e, 20)
    assert TOKEN not in caplog.text and "Wert: " not in caplog.text
    assert TOKEN not in json.dumps(e.sched.runs())


def test_weekly_digest_waits_for_the_retry(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(5, 18))
    settings = n.load_settings(e.engine)
    settings.weekly_weekday = 4
    n.save_settings(e.engine, settings)
    e.provider.fail = True
    e.sched.tick()
    assert not any("Wochenbericht" in t for t in bot.texts)
    e.provider.fail = False
    pass_time(e, 10)
    assert sum("Wochenbericht" in t for t in bot.texts) == 1
    assert "Stand 05.01.2024" in next(t for t in bot.texts if "Wochenbericht" in t)


def test_retry_does_not_repeat_the_request_for_a_rate_that_arrived(tmp_path: Path) -> None:
    """``skip`` leaves out instruments and pairs, and keeps the pair of a skipped instrument."""
    asked: list[str] = []

    class Fx:
        def capabilities(self):  # type: ignore[no-untyped-def]
            return CAPS

        def rates(self, base, quote, start, end):  # type: ignore[no-untyped-def]
            asked.append(f"{base}/{quote}")
            return []

    app = create_app(tmp_path)
    store = MarketStore(tmp_path)
    market = Picky([])
    load_universe(app.state.engine, store=store)
    usd = "USSYNTH00001"  # not in the starter universe
    InstrumentMaster(app.state.engine).upsert(
        Listed(
            usd, "Synthetic", "USD", ListedType.EQUITY, tickers={"yahoo": "SYN"}, user_added=True
        )
    )
    today = at(5, 18).date()
    update_all(app.state.engine, store, market, Fx(), today, only={usd}, skip={usd})
    assert market.asked == [] and asked == ["EUR/USD"]
    asked.clear()
    update_all(app.state.engine, store, market, Fx(), today, only={usd}, skip={"EUR/USD"})
    assert market.asked == [usd] and asked == []


def test_outage_notice_is_held_back_while_a_retry_is_still_to_come(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(5, 18))
    propose_once(e)
    e.provider.fail = bot.down = True
    e.sched.tick()
    bot.down = False  # Telegram is back first, the provider is not yet
    e.clock.now += timedelta(minutes=2)
    e.sched.tick()
    early = "\n".join(bot.texts)
    assert PROPOSAL in early and "Datenproblem" not in early
    assert all(t.endswith("keine Anlageberatung.") for t in bot.texts)
    assert e.sched.runs()[0]["detail"]["notification"]["delivered_at"]
    e.provider.fail = False
    pass_time(e, 30)
    assert "Datenproblem" not in "\n".join(bot.texts)
    assert outbox.load(e.engine)["entries"] == []


def test_a_failure_for_good_stays_on_record_through_the_retry(tmp_path: Path) -> None:
    e, _ = setup(tmp_path, at(5, 18))

    class Mixed(Picky):
        def bars(self, instrument_id, start, end):  # type: ignore[no-untyped-def]
            if instrument_id == ISIN:
                self.asked.append(instrument_id)
                raise ProviderError("data.error.no_data", "gone")
            return super().bars(instrument_id, start, end)  # type: ignore[no-untyped-call]

    provider = Mixed(e.provider.days, down={OTHER})
    e.sched.provider_factory = lambda: (provider, _no_fx())
    e.sim.ledger.add_instrument(Instrument(OTHER, InstrumentType.STOCK, "EUR"))
    e.store.write_bars(
        [Bar(OTHER, d, D(20), None, None, "t", f"o:{d}") for d in e.provider.days], NOW
    )
    e.sim.create("q", "q", SimConfig((OTHER,), e.provider.days[0], D(1000)), NOW)
    e.sched.tick()
    provider.down.clear()
    provider.asked.clear()
    pass_time(e, 5)
    assert provider.asked == [OTHER]
    retry = e.sched.runs()[0]
    assert retry["status"] == "failed" and not retry["detail"]["retry_pending"]
    assert [x["subject"] for x in retry["detail"]["data_errors"]] == [ISIN]


def two_instruments(e: Env) -> Picky:
    """A second depot holding ``OTHER``, served by a provider that fails per instrument."""
    provider = Picky(e.provider.days)
    e.sched.provider_factory = lambda: (provider, _no_fx())
    e.sim.ledger.add_instrument(Instrument(OTHER, InstrumentType.STOCK, "EUR"))
    e.store.write_bars(
        [Bar(OTHER, d, D(20), None, None, "t", f"o:{d}") for d in e.provider.days], NOW
    )
    e.sim.create("q", "q", SimConfig((OTHER,), e.provider.days[0], D(1000)), NOW)
    return provider


def test_wider_outage_next_day_is_reported_once_more(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(4, 18), events=["data_problem"])
    provider = two_instruments(e)
    provider.down = {OTHER}
    e.sched.tick()
    pass_time(e, 300, 5)
    assert sum("Datenproblem" in t for t in bot.texts) == 1
    bot.texts.clear()
    provider.down = {ISIN, OTHER}
    e.clock.now = at(5, 18)
    e.sched.tick()
    pass_time(e, 300, 5)
    (message,) = [t for t in bot.texts if "Datenproblem" in t]
    assert ISIN in message and "kein Kurs" in message
    bot.texts.clear()
    e.clock.now = at(6, 18)  # nothing new: the same sources are still away
    e.sched.tick()
    pass_time(e, 300, 5)
    assert not any("Datenproblem" in t for t in bot.texts)


def test_source_that_fails_again_after_recovering_is_news(tmp_path: Path) -> None:
    e, bot = setup(tmp_path, at(3, 18), events=["data_problem"])
    provider = two_instruments(e)
    for day, down in ((3, {ISIN, OTHER}), (4, {OTHER}), (5, {ISIN, OTHER})):
        bot.texts.clear()
        provider.down = down
        e.clock.now = at(day, 18)
        e.sched.tick()
        pass_time(e, 300, 5)
        assert sum("Datenproblem" in t for t in bot.texts) == (day != 4), day


def test_unreachable_source_mutes_neither_a_failed_depot_nor_other_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e, bot = setup(tmp_path, at(4, 18), events=["data_problem"])
    provider = two_instruments(e)
    provider.down = {OTHER}
    e.sched.tick()
    pass_time(e, 300, 5)
    bot.texts.clear()

    original = provider.bars

    def bars(instrument_id, start, end):  # type: ignore[no-untyped-def]
        if instrument_id == ISIN:
            raise ProviderError("data.error.no_data", "gone")
        return original(instrument_id, start, end)  # type: ignore[no-untyped-call]

    advance = Simulator.advance

    def broken(self, pid, *args, **kwargs):  # type: ignore[no-untyped-def]
        if pid == "p":
            raise RuntimeError("boom")
        return advance(self, pid, *args, **kwargs)

    provider.bars = bars  # type: ignore[method-assign]
    monkeypatch.setattr(Simulator, "advance", broken)
    e.clock.now = at(5, 18)
    e.sched.tick()
    pass_time(e, 300, 5)
    text = "\n\n".join(bot.texts)
    assert text.count("Fortschreibung für Depot „p“ fehlgeschlagen") == 1  # not once per retry
    assert text.count(f"Fehler bei der Aktualisierung ({ISIN})") == 1
