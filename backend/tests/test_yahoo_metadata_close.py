"""#252: a finished day without a close row takes it from the chart metadata.

Synthetic responses in the yfinance 1.8 shape; ``yf.Ticker`` faked, no network.
"""

from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import yfinance

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.store import MarketStore
from foliosimlab.data.update import update_all
from foliosimlab.data.yahoo import YahooProvider
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.engine import Simulator
from test_late_actions import NoFx
from test_sim import NOW
from test_yahoo import BERLIN, FRI, THU, WED, Ticker, database

NAN = float("nan")
EVENING = datetime(2024, 1, 5, 18, 0, tzinfo=BERLIN)
SATURDAY = datetime(2024, 1, 6, 9, 0, tzinfo=BERLIN)
TUESDAY = datetime(2024, 1, 9, 9, 0, tzinfo=BERLIN)
NEWEST = "yahoo:X.DE:2024-01-05:regularMarketPrice"


def answer(
    closes: tuple[float, ...] = (98.0, 100.0, NAN),
    split: float = 0.0,
    dividend: float = 0.0,
    adj: tuple[float, ...] | None = None,
) -> pd.DataFrame:
    """Wed to Fri; action on Friday."""
    days = [WED, THU, FRI][: len(closes)]
    last = [0.0] * (len(days) - 1)
    return pd.DataFrame(
        {"Open": 90.0, "High": 130.0, "Low": 80.0, "Close": closes, "Adj Close": adj or closes,
         "Volume": 1000, "Dividends": [*last, dividend], "Stock Splits": [*last, split]},
        index=pd.DatetimeIndex([str(d) for d in days], tz=BERLIN),
    )  # fmt: skip


def meta(at: str | None = "2024-01-05 17:36", price: float | None = 101.5) -> dict[str, Any]:
    end = pd.Timestamp("2024-01-05 17:30", tz=BERLIN)
    out: dict[str, Any] = {
        "exchangeTimezoneName": "Europe/Berlin",
        "currentTradingPeriod": {"regular": {"end": end}},
    }
    if at is not None:
        out["regularMarketTime"] = pd.Timestamp(at, tz=BERLIN)
    if price is not None:
        out["regularMarketPrice"] = price
    return out


@pytest.fixture
def yahoo(monkeypatch: pytest.MonkeyPatch) -> type[Ticker]:
    monkeypatch.setattr(yfinance, "Ticker", Ticker)
    monkeypatch.setattr(Ticker, "meta", meta())
    monkeypatch.setattr(Ticker, "frame", answer(), raising=False)
    return Ticker


def provider(now: datetime) -> YahooProvider:
    return YahooProvider({"X": "X.DE"}, sleep=lambda _: None, now=lambda: now)


def closes(now: datetime) -> list[tuple[date, D]]:
    return [(b.day, b.close) for b in provider(now).bars("X", WED, FRI)]


BEFORE = [(WED, D(98)), (THU, D(100))]


def provider_for(iid: str) -> YahooProvider:
    return YahooProvider({iid: "X.DE"}, sleep=lambda _: None, now=lambda: SATURDAY)


@pytest.mark.parametrize("now", [EVENING, SATURDAY, TUESDAY])
def test_finished_day_takes_the_metadata_price(yahoo: type[Ticker], now: datetime) -> None:
    if now != EVENING:  # Yahoo's current session is then a later one
        yahoo.meta.pop("currentTradingPeriod")
    bars = provider(now).bars("X", WED, FRI)
    assert [(b.day, b.close) for b in bars] == [*BEFORE, (FRI, D("101.5"))]
    assert (bars[-1].adj_factor, bars[-1].volume) == (D(1), D(1000))
    assert [b.source_ref for b in bars] == [
        "yahoo:X.DE:2024-01-03",
        "yahoo:X.DE:2024-01-04",
        NEWEST,
    ]


@pytest.mark.parametrize(
    ("changed", "now"),
    [
        (meta(at="2024-01-04 17:36"), SATURDAY),  # another day
        (meta(at="2024-01-08 09:05"), TUESDAY),  # a later day
        (meta(at=None), SATURDAY),
        (meta(price=None), SATURDAY),
        (meta(price=NAN), SATURDAY),
        (meta(price=0.0), SATURDAY),
        ({}, TUESDAY),
        (meta(at="2024-01-05 11:00"), datetime(2024, 1, 5, 11, 0, tzinfo=BERLIN)),  # running
        (meta(), datetime(2024, 1, 5, 17, 54, tzinfo=BERLIN)),  # delay not over
    ],
)
def test_no_price_without_matching_metadata(
    yahoo: type[Ticker], changed: dict[str, Any], now: datetime
) -> None:
    yahoo.meta = changed
    assert closes(now) == BEFORE


def test_market_time_is_read_on_the_exchange_clock(yahoo: type[Ticker]) -> None:
    # 23:30 UTC on Thursday is already Friday in Berlin
    yahoo.meta["regularMarketTime"] = pd.Timestamp("2024-01-04 23:30", tz="UTC")
    assert closes(SATURDAY)[-1] == (FRI, D("101.5"))


def test_older_row_without_a_close_stays_missing(yahoo: type[Ticker]) -> None:
    yahoo.meta = meta(at="2024-01-04 17:36")
    yahoo.frame = answer((98.0, NAN, 102.0))
    assert closes(SATURDAY) == [(WED, D(98)), (FRI, D(102))]
    yahoo.meta = meta()
    assert closes(SATURDAY) == [(WED, D(98)), (FRI, D(102))]


@pytest.mark.parametrize(("split", "dividend"), [(2.0, 0.0), (0.0, 2.0), (2.0, 1.0)])
def test_action_on_that_day_arrives_with_the_price(
    yahoo: type[Ticker], split: float, dividend: float
) -> None:
    yahoo.frame = answer((49.0, 50.0, NAN), split=split, dividend=dividend)
    yahoo.meta = meta(price=51.0)
    running = provider(datetime(2024, 1, 5, 11, 0, tzinfo=BERLIN))
    assert running.corporate_actions("X", WED, FRI) == []
    market = provider(SATURDAY)
    last = market.bars("X", WED, FRI)[-1]
    assert (last.day, last.close, last.adj_factor) == (FRI, D(51), D(1))
    got = {(a.kind.value, a.ex_date, a.value) for a in market.corporate_actions("X", WED, FRI)}
    expected = {("split", FRI, D(2))} if split else set()
    if dividend:
        expected.add(("dividend", FRI, D(str(dividend))))
    assert got == expected


def test_filled_row_replaces_the_bar(yahoo: type[Ticker], tmp_path: Path) -> None:
    engine, store = database(tmp_path), MarketStore(tmp_path)
    ledger = LedgerService(engine)
    ledger.add_instrument(Instrument("DE0007164600", InstrumentType.STOCK, "EUR"))

    def update() -> None:
        only = {"DE0007164600"}
        market = provider_for("DE0007164600")  # a new provider: each update asks again
        update_all(engine, store, market, NoFx(), FRI, since=WED, now=SATURDAY, only=only)

    def newest() -> tuple[date, D, str]:
        b = store.bars("DE0007164600")[-1]
        return b.day, b.close, b.source_ref

    update()
    assert newest() == (FRI, D("101.5"), NEWEST)
    yahoo.frame = answer((98.0, 100.0, 101.25))
    update()
    assert newest() == (FRI, D("101.25"), "yahoo:X.DE:2024-01-05")
    assert len(store.bars("DE0007164600")) == 3


def test_portfolio_simulates_the_finished_day(yahoo: type[Ticker], tmp_path: Path) -> None:
    iid = "DE0007164600"
    engine, store = database(tmp_path), MarketStore(tmp_path)
    ledger = LedgerService(engine)
    ledger.add_instrument(Instrument(iid, InstrumentType.STOCK, "EUR"))
    sim = Simulator(ledger, store, engine)
    sim.create("p", "p", SimConfig((iid,), WED, D("10000")), NOW)
    market = provider_for(iid)
    progress = update_all(engine, store, market, NoFx(), FRI, since=WED, now=SATURDAY, only={iid})
    assert progress.errors == []
    sim.advance("p")
    assert sim.last_day("p") == FRI
    assert store.bars(iid)[-1].close == D("101.5")
