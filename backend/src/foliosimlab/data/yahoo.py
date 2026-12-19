"""Yahoo Finance adapter (``yfinance``, Apache-2.0).

Yahoo terms: personal use, data fetched by the user at runtime; it is cached
locally and never committed or redistributed (``redistribution_allowed=False``).

Yahoo's ``Close`` and ``Dividends`` are already split-adjusted. The port wants raw
prices, so they are multiplied back by the product of all *later* splits
(``Close * prod(ratio for splits after the bar)``) and the split itself is reported as a
corporate action. Rounding rules (explicit, ``ROUND_HALF_EVEN``): prices to 4, dividends
to 6 decimals (Yahoo delivers binary floats; their noise digits are not data), volume to
whole shares, ``adj_factor`` to 8. ``adj_factor = Adj Close / raw close`` covers splits and
dividends (Yahoo's ``Adj Close`` is split-adjusted already, so it is not scaled back), so it is
1 for an instrument without either.

A day is only delivered once its exchange session is over (:func:`finished_rows`); Yahoo's row
for a running session holds the latest price, not a close. Yahoo sometimes leaves the close of
a finished day empty; the newest row then takes the price from the chart metadata
(:func:`_metadata_close`).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from foliosimlab.data.ports import (
    Bar,
    CorporateAction,
    CorporateActionKind,
    InstrumentRef,
    ProviderCapabilities,
    ProviderError,
)

PROVIDER_ID = "yahoo"
RATE_LIMIT_PER_MINUTE = 30
RETRYABLE = frozenset({"data.error.network", "data.error.rate_limited"})
# Closing auction plus Yahoo's quote delay. Xetra: session ends 17:30, close available by
# 17:55, before the default update at 18:00.
SESSION_END_MARGIN = timedelta(minutes=25)
# UTC-12 is the last time zone to finish a calendar day.
_LAST_ZONE_OFFSET = timedelta(hours=12)
D = Decimal
_P4, _P6, _P8, _P0 = D("0.0001"), D("0.000001"), D("0.00000001"), D(1)


@dataclass(frozen=True)
class YahooRow:
    """One day as delivered by Yahoo (split-adjusted close, floats converted to Decimal)."""

    day: date
    close: Decimal
    adj_close: Decimal
    volume: Decimal | None
    dividend: Decimal  # 0 if none
    split: Decimal  # 0 if none, else new shares per old share
    exchange_tz: str | None = None  # IANA name from the response metadata
    session_end: datetime | None = None  # end of this day's regular session, if Yahoo says so
    priced: bool = True  # False: the row only announces a dividend or split, close is 0
    from_metadata: bool = False  # True: close taken from the metadata, the row had none


History = Callable[[str, date, date], list[YahooRow]]


def _dec(value: Any, quantum: Decimal) -> Decimal:
    return D(repr(float(value))).quantize(quantum, rounding=ROUND_HALF_EVEN)


def _session(meta: dict[str, Any]) -> tuple[str | None, datetime | None]:
    """Exchange time zone and end of the current regular session from the chart metadata."""
    period = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    end = period.get("end")
    aware = isinstance(end, datetime) and end.tzinfo is not None
    return meta.get("exchangeTimezoneName"), end if aware else None


def _metadata_close(meta: dict[str, Any], day: date, zone: str | None) -> Decimal | None:
    """``regularMarketPrice`` if ``regularMarketTime`` falls on ``day`` at the exchange.

    Whether that session is over is decided by :func:`finished_rows`, like for any row.
    """
    price, at = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if not isinstance(price, int | float) or not (math.isfinite(price) and price > 0):
        return None
    if not isinstance(at, datetime) or at.tzinfo is None or zone is None:
        return None
    try:
        traded = at.astimezone(ZoneInfo(zone)).date()
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return _dec(price, _P8) if traded == day else None


def _session_over(row: YahooRow, now: datetime) -> bool:
    """Whether ``row`` holds a close. Judged by the exchange's clock; in doubt: no.

    Today's row (exchange date) needs the session end from the metadata. Without a usable
    time zone a day counts as over once it has ended everywhere.
    """
    try:
        zone = ZoneInfo(row.exchange_tz) if row.exchange_tz else None
    except (ZoneInfoNotFoundError, ValueError):
        zone = None
    if zone is None:
        return row.day < (now.astimezone(UTC) - _LAST_ZONE_OFFSET).date()
    today = now.astimezone(zone).date()
    if row.day != today:
        return row.day < today
    return row.session_end is not None and now >= row.session_end + SESSION_END_MARGIN


def finished_rows(rows: Iterable[YahooRow], now: datetime) -> list[YahooRow]:
    """The days whose session is over, as Yahoo would deliver them without the later ones.

    Yahoo already restates earlier rows for a split or dividend of a running day. That is
    undone, so that action and price arrive together with the finished day:

    * split ``s``: close, adjusted close and dividend are multiplied by ``s`` and volume is
      divided by it;
    * dividend: the last finished day's ``Adj Close / Close`` holds exactly the pending
      dividend factor (1 if Yahoo has not applied it), which is divided out of all days.
    """
    ordered = sorted(rows, key=lambda r: r.day)
    cut = next((i for i, r in enumerate(ordered) if not _session_over(r, now)), len(ordered))
    done = [r for r in ordered[:cut] if r.priced]
    pending = ordered[cut:]
    if not done or not pending:
        return done
    split = D(1)
    for r in pending:
        if r.split > 0:
            split *= r.split
    dividend = D(1)
    if any(r.dividend > 0 for r in pending) and done[-1].adj_close > 0:
        dividend = done[-1].adj_close / done[-1].close
    return [
        replace(
            r,
            close=r.close * split,
            adj_close=r.adj_close * split / dividend,
            volume=None if r.volume is None else r.volume / split,
            dividend=r.dividend * split,
        )
        for r in done
    ]


def yfinance_history(ticker: str, start: date, end: date) -> list[YahooRow]:
    """Default backend: one ``yfinance`` request. Translates failures to ``ProviderError``."""
    import pandas as pd
    import yfinance as yf
    from yfinance.exceptions import YFRateLimitError

    try:
        handle = yf.Ticker(ticker)
        df = handle.history(
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),  # yfinance end is exclusive
            auto_adjust=False,
            actions=True,
            raise_errors=True,
        )
    except YFRateLimitError as exc:
        raise ProviderError("data.error.rate_limited", str(exc)) from exc
    except Exception as exc:  # yfinance raises many types; network is the common cause
        text = str(exc)
        if "delisted" in text or "No data found" in text or "Not Found" in text:
            raise ProviderError("data.error.no_data", f"{ticker}: {text}") from exc
        raise ProviderError("data.error.network", f"{ticker}: {text}") from exc
    meta: dict[str, Any] = {}
    try:
        meta = handle.get_history_metadata()
        exchange_tz, session_end = _session(meta)
    except Exception:  # no metadata: finished_rows falls back to the strict rule
        exchange_tz, session_end = None, None
    newest = max((ts.date() for ts in df.index), default=None)
    rows = []
    for ts, r in df.iterrows():
        dividend = r.get("Dividends", 0)
        split = r.get("Stock Splits", 0)
        dividend = 0 if pd.isna(dividend) else dividend
        split = 0 if pd.isna(split) else split
        priced = not (pd.isna(r["Close"]) or pd.isna(r["Adj Close"]))
        close = adj_close = D(0)
        from_metadata = False
        if priced:
            close, adj_close = _dec(r["Close"], _P8), _dec(r["Adj Close"], _P8)
        elif pd.isna(r["Close"]) and ts.date() == newest:
            last = _metadata_close(meta, ts.date(), exchange_tz)
            if last is not None:  # no later split or dividend exists: adjusted = close
                close = adj_close = last
                priced = from_metadata = True
        if not priced and not (dividend or split):
            continue
        rows.append(
            YahooRow(
                day=ts.date(),
                close=close,
                adj_close=adj_close,
                volume=None if pd.isna(r["Volume"]) else _dec(r["Volume"], _P0),
                dividend=_dec(dividend, _P8),
                split=_dec(split, _P8),
                priced=priced,
                from_metadata=from_metadata,
                exchange_tz=exchange_tz,
                session_end=session_end
                if session_end is not None and session_end.date() == ts.date()
                else None,
            )
        )
    return rows


class YahooProvider:
    """``MarketDataProvider`` over Yahoo. ``tickers`` maps instrument id -> Yahoo symbol."""

    def __init__(
        self,
        tickers: dict[str, str],
        currencies: dict[str, str] | None = None,
        history: History = yfinance_history,
        max_attempts: int = 3,
        backoff_seconds: float = 2.0,
        rate_limit_per_minute: int = RATE_LIMIT_PER_MINUTE,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.tickers = tickers
        self.currencies = currencies or {}
        self._history = history
        self._max_attempts = max_attempts
        self._backoff = backoff_seconds
        self._min_interval = 60.0 / rate_limit_per_minute
        self._sleep = sleep
        self._clock = clock
        self._now = now  # timezone-aware; decides which sessions are over
        self._last_request: float | None = None
        self._memo: tuple[tuple[str, date, date], list[YahooRow]] | None = None

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id=PROVIDER_ID,
            has_delisted=False,
            has_corporate_actions=True,
            has_publication_timestamp=False,
            redistribution_allowed=False,
            licence_id="yahoo-terms-personal-use",
            rate_limit_per_minute=RATE_LIMIT_PER_MINUTE,
        )

    def instruments(self) -> list[InstrumentRef]:
        return [
            InstrumentRef(i, self.currencies.get(i, ""), ticker=t)
            for i, t in sorted(self.tickers.items())
        ]

    # -- fetching -----------------------------------------------------------
    def _throttle(self) -> None:
        if self._last_request is not None:
            wait = self._min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _rows(self, instrument_id: str, start: date, end: date) -> list[YahooRow]:
        key = (instrument_id, start, end)
        if self._memo is not None and self._memo[0] == key:
            return self._memo[1]  # bars() and corporate_actions() share one request
        ticker = self.tickers.get(instrument_id)
        if ticker is None:
            raise ProviderError("data.error.unknown_instrument", instrument_id)
        for attempt in range(1, self._max_attempts + 1):
            self._throttle()
            asked = self._now()  # the answer is as of the request, not of its arrival
            try:
                rows = self._history(ticker, start, end)
                break
            except ProviderError as exc:
                if exc.key not in RETRYABLE or attempt == self._max_attempts:
                    raise
                self._sleep(self._backoff * 2 ** (attempt - 1))
        if not rows:
            raise ProviderError("data.error.no_data", f"{ticker} {start}..{end}")
        rows = finished_rows(rows, asked)  # may be empty: the day is not over, not an error
        self._memo = (key, rows)
        return rows

    @staticmethod
    def _later_split_factor(rows: Iterable[YahooRow]) -> dict[date, Decimal]:
        """Per day: product of the ratios of all splits strictly after that day."""
        out: dict[date, Decimal] = {}
        running = D(1)
        for r in sorted(rows, key=lambda r: r.day, reverse=True):
            out[r.day] = running
            if r.split > 0:
                running *= r.split
        return out

    def bars(self, instrument_id: str, start: date, end: date) -> list[Bar]:
        rows = self._rows(instrument_id, start, end)
        factor = self._later_split_factor(rows)
        ref = f"yahoo:{self.tickers[instrument_id]}"
        out = []
        for r in sorted(rows, key=lambda r: r.day):
            f = factor[r.day]
            raw = (r.close * f).quantize(_P4, rounding=ROUND_HALF_EVEN)
            adj = (r.adj_close / raw).quantize(_P8, rounding=ROUND_HALF_EVEN) if raw else None
            vol = None if r.volume is None else (r.volume / f).quantize(_P0, ROUND_HALF_EVEN)
            source = f"{ref}:{r.day}" + (":regularMarketPrice" if r.from_metadata else "")
            out.append(Bar(instrument_id, r.day, raw, adj, vol, PROVIDER_ID, source))
        return out

    def corporate_actions(
        self, instrument_id: str, start: date, end: date
    ) -> list[CorporateAction]:
        rows = self._rows(instrument_id, start, end)
        factor = self._later_split_factor(rows)
        ref = f"yahoo:{self.tickers[instrument_id]}"
        out = []
        for r in sorted(rows, key=lambda r: r.day):
            if r.dividend > 0:
                # dividend is quoted in the share units valid on its ex-date
                value = (r.dividend * factor[r.day]).quantize(_P6, rounding=ROUND_HALF_EVEN)
                out.append(
                    CorporateAction(
                        instrument_id,
                        r.day,
                        CorporateActionKind.DIVIDEND,
                        value,
                        PROVIDER_ID,
                        f"{ref}:{r.day}:dividend",
                    )
                )
            if r.split > 0:
                out.append(
                    CorporateAction(
                        instrument_id,
                        r.day,
                        CorporateActionKind.SPLIT,
                        r.split,
                        PROVIDER_ID,
                        f"{ref}:{r.day}:split",
                    )
                )
        return out
