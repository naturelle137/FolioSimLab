"""#236: no bar before the exchange session is over. Offline: history and ``yf.Ticker`` faked."""

from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import yfinance
from sqlalchemy import Engine

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.data.service import refresh
from foliosimlab.data.store import MarketStore
from foliosimlab.data.yahoo import YahooProvider, YahooRow, yfinance_history

BERLIN = ZoneInfo("Europe/Berlin")
NEW_YORK = ZoneInfo("America/New_York")
# Wed 3, Thu 4, Fri 5 January 2024
WED, THU, FRI = date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)


def row(
    day: date,
    close: str,
    adj: str | None = None,
    dividend: str = "0",
    split: str = "0",
    zone: ZoneInfo | None = BERLIN,
    end: str | None = "17:30",
) -> YahooRow:
    session_end = None
    if zone is not None and end is not None:
        session_end = datetime.fromisoformat(f"{day}T{end}").replace(tzinfo=zone)
    return YahooRow(
        day, D(close), D(adj or close), D(1000), D(dividend), D(split),
        None if zone is None else zone.key, session_end,
    )  # fmt: skip


def provider(rows: list[YahooRow], now: datetime) -> YahooProvider:
    return YahooProvider(
        {"X": "X"}, history=lambda *_: rows, sleep=lambda _: None, now=lambda: now
    )


def days(rows: list[YahooRow], now: datetime) -> list[date]:
    return [b.day for b in provider(rows, now).bars("X", WED, FRI)]


@pytest.mark.parametrize(
    ("clock", "delivered"),
    [("10:00", False), ("17:35", False), ("17:54", False), ("17:55", True), ("18:00", True)],
)
def test_running_day_waits_for_session_end_and_delay(clock: str, delivered: bool) -> None:
    now = datetime.fromisoformat(f"2024-01-05T{clock}").replace(tzinfo=BERLIN)
    got = days([row(THU, "100"), row(FRI, "120")], now)
    assert got == ([THU, FRI] if delivered else [THU])


def test_new_york_is_still_open_in_the_german_evening() -> None:
    rows = [row(d, "100", zone=NEW_YORK, end="16:00") for d in (THU, FRI)]
    assert days(rows, datetime(2024, 1, 5, 18, 0, tzinfo=BERLIN)) == [THU]
    assert days(rows, datetime(2024, 1, 5, 23, 0, tzinfo=BERLIN)) == [THU, FRI]
    # already Saturday in Germany: New York's Friday is over by its own clock
    assert days(rows, datetime(2024, 1, 6, 0, 30, tzinfo=BERLIN)) == [THU, FRI]


def test_weekend_delivers_friday() -> None:
    # Yahoo's current session is then Monday's, so Friday's row carries no session end
    rows = [row(THU, "100", end=None), row(FRI, "101", end=None)]
    assert days(rows, datetime(2024, 1, 6, 10, 0, tzinfo=BERLIN)) == [THU, FRI]


def test_missing_session_end_drops_the_exchange_day() -> None:
    rows = [row(THU, "100", end=None), row(FRI, "120", end=None)]
    assert days(rows, datetime(2024, 1, 5, 23, 59, tzinfo=BERLIN)) == [THU]
    assert days(rows, datetime(2024, 1, 6, 0, 0, tzinfo=BERLIN)) == [THU, FRI]


@pytest.mark.parametrize("name", [None, "Nowhere/Unknown"])
def test_without_a_time_zone_the_day_must_be_over_everywhere(name: str | None) -> None:
    rows = [YahooRow(d, D(1), D(1), None, D(0), D(0), name) for d in (THU, FRI)]
    assert days(rows, datetime(2024, 1, 6, 11, 59, tzinfo=UTC)) == [THU]
    assert days(rows, datetime(2024, 1, 6, 12, 0, tzinfo=UTC)) == [THU, FRI]


def test_answer_with_only_the_unfinished_day_is_not_an_error(tmp_path: Path) -> None:
    engine, store = database(tmp_path), MarketStore(tmp_path)
    now = datetime(2024, 1, 5, 10, 0, tzinfo=BERLIN)
    report = refresh(provider([row(FRI, "120")], now), store, engine, "X", FRI, FRI, now)
    assert (report.bars_stored, report.actions_stored, report.issues) == (0, 0, [])
    assert store.bar_dates("X") == []


def database(data_dir: Path) -> Engine:
    engine = make_engine(data_dir)
    run_migrations(engine)
    return engine


class Feed:
    """Yahoo's answer for a 100 EUR share with an action on Friday, during and after Friday.

    Earlier rows are restated as soon as Friday's row exists, like Yahoo does.
    """

    def __init__(self, split: str = "0", dividend: str = "0") -> None:
        self.split, self.dividend = split, dividend
        self.now = datetime(2024, 1, 4, 18, 0, tzinfo=BERLIN)
        self.requests = 0

    def history(self, ticker: str, start: date, end: date) -> list[YahooRow]:
        self.requests += 1
        running = self.now.date() >= FRI
        s = D(self.split) if running and D(self.split) else D(1)
        close = D(100) / s
        factor = D(1) - D(self.dividend) / close if running else D(1)
        rows = [row(d, str(close), str(close * factor)) for d in (WED, THU)]
        if running:
            last = str(close - D(self.dividend))
            rows.append(row(FRI, last, dividend=self.dividend, split=self.split))
        return [r for r in rows if start <= r.day <= end]

    def update(self, tmp_path: Path) -> None:
        market = YahooProvider(
            {"X": "X"}, history=self.history, sleep=lambda _: None, now=lambda: self.now
        )
        engine = database(tmp_path)
        refresh(market, MarketStore(tmp_path), engine, "X", WED, self.now.date(), self.now)


def stored(store: MarketStore) -> list[tuple[date, D, D | None]]:
    return [(b.day, b.close, b.adj_factor) for b in store.bars("X")]


BEFORE = [(WED, D(100), D(1)), (THU, D(100), D(1))]


@pytest.mark.parametrize(
    ("split", "dividend", "friday", "past_factor"),
    [
        ("2", "0", D(50), D("0.5")),
        ("0", "2", D(98), D("0.98")),
        ("2", "1", D(49), D("0.49")),
    ],
)
def test_action_on_the_running_day_waits_with_its_bar(
    tmp_path: Path, split: str, dividend: str, friday: D, past_factor: D
) -> None:
    feed, store = Feed(split, dividend), MarketStore(tmp_path)
    feed.update(tmp_path)
    for hour in (10, 17):  # repeated runs before the close: one request each, nothing changes
        feed.now, feed.requests = datetime(2024, 1, 5, hour, 0, tzinfo=BERLIN), 0
        feed.update(tmp_path)
        assert feed.requests == 1
        assert stored(store) == BEFORE
        assert store.corporate_actions("X", FRI) == []
    feed.now = datetime(2024, 1, 5, 18, 0, tzinfo=BERLIN)
    feed.update(tmp_path)
    assert stored(store) == [
        (WED, D(100), past_factor),
        (THU, D(100), past_factor),
        (FRI, friday, D(1)),
    ]
    assert len(store.corporate_actions("X", FRI)) == (split != "0") + (dividend != "0")


@pytest.mark.parametrize(("split", "dividend"), [("2", "0"), ("0", "2"), ("2", "1")])
def test_first_load_during_trading_hours(tmp_path: Path, split: str, dividend: str) -> None:
    feed, store = Feed(split, dividend), MarketStore(tmp_path)
    feed.now = datetime(2024, 1, 5, 10, 0, tzinfo=BERLIN)
    feed.update(tmp_path)
    assert stored(store) == BEFORE
    assert store.corporate_actions("X", FRI) == []


def test_dividend_yahoo_has_not_applied_yet_leaves_the_past_alone() -> None:
    rows = [row(WED, "100", "99"), row(THU, "100"), row(FRI, "98", dividend="2")]
    bars = provider(rows, datetime(2024, 1, 5, 10, 0, tzinfo=BERLIN)).bars("X", WED, FRI)
    assert [b.adj_factor for b in bars] == [D("0.99"), D(1)]


class Ticker:
    """``yf.Ticker`` with the response shape of yfinance 1.8 (checked against live SAP.DE)."""

    meta: dict[str, Any] = {}
    frame: pd.DataFrame

    def __init__(self, symbol: str) -> None:
        pass

    def history(self, **_: Any) -> pd.DataFrame:
        return self.frame

    def get_history_metadata(self) -> dict[str, Any]:
        return self.meta


def frame(*closes: float, split: float = 0.0) -> pd.DataFrame:
    index = pd.DatetimeIndex([f"2024-01-0{4 + i}" for i in range(len(closes))], tz=BERLIN)
    splits = [0.0] * (len(closes) - 1) + [split]
    return pd.DataFrame(
        {"Close": closes, "Adj Close": closes, "Volume": 1000, "Dividends": 0.0,
         "Stock Splits": splits},
        index=index,
    )  # fmt: skip


def test_yfinance_backend_reads_session_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    end = pd.Timestamp("2024-01-05 17:30", tz=BERLIN)
    Ticker.meta = {
        "exchangeTimezoneName": "Europe/Berlin",
        "currentTradingPeriod": {"regular": {"end": end}},
    }
    Ticker.frame = frame(100.0, 120.0)
    monkeypatch.setattr(yfinance, "Ticker", Ticker)
    rows = yfinance_history("X.DE", THU, FRI)
    assert [(r.day, r.exchange_tz, r.session_end) for r in rows] == [
        (THU, "Europe/Berlin", None),
        (FRI, "Europe/Berlin", end),
    ]
    Ticker.meta = {}
    assert [(r.exchange_tz, r.session_end) for r in yfinance_history("X.DE", THU, FRI)] == [
        (None, None),
        (None, None),
    ]


def test_split_announced_without_a_price_is_still_taken_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Ticker.meta = {"exchangeTimezoneName": "Europe/Berlin"}
    Ticker.frame = frame(50.0, float("nan"), split=2.0)
    monkeypatch.setattr(yfinance, "Ticker", Ticker)
    market = YahooProvider(
        {"X": "X.DE"}, sleep=lambda _: None, now=lambda: datetime(2024, 1, 5, 8, tzinfo=BERLIN)
    )
    assert [(b.day, b.close) for b in market.bars("X", THU, FRI)] == [(THU, D(100))]
    assert market.corporate_actions("X", THU, FRI) == []
