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

EUR listings of foreign shares (#257): an instrument with a *home ticker* takes its closes from
the EUR listing and everything else from the home listing. Yahoo converts the historical
dividends of a German listing with one current exchange rate, so they are wrong for the past;
the home listing has the declared amounts. Splits, dividends and the dividend part of
``adj_factor`` therefore come from the home listing, and a dividend is converted with the ECB
reference rate of its ex-date (the last one published up to :data:`FX_LOOKBACK` before it;
without one the update fails, no rate is assumed). ``data_from`` cuts off the years for which a
listing's history is known to be wrong or absent.

Shares without a EUR listing (#343): an instrument with only a home ticker has its EUR close
derived per day as ``home close / unit / ECB reference rate of the same day``. A day without a
rate of its own gets no close, never one from a neighbouring day (a day the ECB does not publish
is a day without a price, like a closed exchange). These bars and the actions of the home
listing are stored under the provider id :data:`~foliosimlab.data.store.DERIVED`, so that every
reader can tell them from quotes (data status, valuations, journal). Dividends and splits come
from the home listing exactly as above. Once a EUR listing is added, its bars are written
under ``yahoo`` and win from their first day on; the derived history before stays.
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
    FxProvider,
    FxRate,
    InstrumentRef,
    ProviderCapabilities,
    ProviderError,
)
from foliosimlab.data.store import DERIVED

PROVIDER_ID = "yahoo"
RATE_LIMIT_PER_MINUTE = 30
RETRYABLE = frozenset({"data.error.network", "data.error.rate_limited"})
# Closing auction plus Yahoo's quote delay. Xetra: session ends 17:30, close available by
# 17:55, before the default update at 18:00.
SESSION_END_MARGIN = timedelta(minutes=25)
# UTC-12 is the last time zone to finish a calendar day.
_LAST_ZONE_OFFSET = timedelta(hours=12)
FX_LOOKBACK = timedelta(days=7)  # longest gap between two ECB reference rates is shorter
# A split of the home listing this recent must also show on the EUR listing, or the closes
# cannot be trusted to be on the same share basis yet.
SPLIT_CHECK = timedelta(days=30)
# Quote units that are not ISO currencies: Yahoo code -> (currency, units per currency unit).
SUBUNITS = {"GBp": ("GBP", 100), "ZAc": ("ZAR", 100), "ILA": ("ILS", 100)}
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
    currency: str | None = None  # quote currency from the response metadata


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
                currency=meta.get("currency"),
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
        home_tickers: dict[str, str] | None = None,
        data_from: dict[str, date] | None = None,
        fx: FxProvider | None = None,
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
        self.home_tickers = home_tickers or {}
        self.data_from = data_from or {}
        self._fx = fx
        self._home_memo: tuple[tuple[str, date, date], list[YahooRow]] | None = None
        # per currency: range asked and its rates, shared by all instruments of one run
        self._fx_memo: dict[str, tuple[date, date, list[FxRate]]] = {}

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
        listed = {**{i: h for i, h in self.home_tickers.items() if i not in self.tickers},
                  **self.tickers}  # fmt: skip
        return [
            InstrumentRef(i, self.currencies.get(i, ""), ticker=t)
            for i, t in sorted(listed.items())
        ]

    def is_derived(self, instrument_id: str) -> bool:
        """Whether the EUR closes come from the home listing (no EUR ticker)."""
        return instrument_id in self.home_tickers and instrument_id not in self.tickers

    def bar_provider_id(self, instrument_id: str) -> str:
        return DERIVED if self.is_derived(instrument_id) else PROVIDER_ID

    # -- fetching -----------------------------------------------------------
    def _throttle(self) -> None:
        if self._last_request is not None:
            wait = self._min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _request(self, ticker: str, start: date, end: date) -> tuple[list[YahooRow], datetime]:
        """One rate-limited request with retries; also returns when it was asked."""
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
        return rows, asked

    def _rows(self, instrument_id: str, start: date, end: date) -> list[YahooRow]:
        ticker = self.tickers.get(instrument_id) or self.home_tickers.get(instrument_id)
        if ticker is None:
            raise ProviderError("data.error.unknown_instrument", instrument_id)
        start = max(start, self.data_from.get(instrument_id, start))
        if start > end:
            return []  # nothing usable in this range
        key = (instrument_id, start, end)
        if self._memo is not None and self._memo[0] == key:
            return self._memo[1]  # bars() and corporate_actions() share one request
        rows, asked = self._request(ticker, start, end)
        rows = finished_rows(rows, asked)  # may be empty: the day is not over, not an error
        self._memo = (key, rows)
        return rows

    def _home_rows(self, instrument_id: str, listing: list[YahooRow]) -> list[YahooRow]:
        """Rows of the home listing up to the last day of the EUR ``listing``.

        Not cut at the home session's end: a split or dividend is known on its ex-date, when
        the home market may still be open. Starts a little early for the factor of the
        first days.
        """
        if not listing:
            return []
        first, last = listing[0].day, listing[-1].day
        key = (instrument_id, first, last)
        if self._home_memo is not None and self._home_memo[0] == key:
            return self._home_memo[1]
        rows, _ = self._request(self.home_tickers[instrument_id], first - FX_LOOKBACK, last)
        rows = sorted((r for r in rows if r.day <= last), key=lambda r: r.day)
        eur_splits = [r.day for r in listing if r.split > 0]
        for r in rows:
            recent = r.split > 0 and r.day >= max(first, last - SPLIT_CHECK)
            if recent and not any(abs((r.day - d).days) <= 3 for d in eur_splits):
                raise ProviderError(
                    "data.error.split_mismatch", f"{instrument_id} {r.day}: {r.split}"
                )
        self._home_memo = (key, rows)
        return rows

    @staticmethod
    def _later_split_factor(
        days: Iterable[date], splits: Iterable[tuple[date, Decimal]]
    ) -> dict[date, Decimal]:
        """Per day: product of the ratios of all splits strictly after that day."""
        later = sorted(splits, reverse=True)
        out: dict[date, Decimal] = {}
        running, i = D(1), 0
        for day in sorted(days, reverse=True):
            while i < len(later) and later[i][0] > day:
                running *= later[i][1]
                i += 1
            out[day] = running
        return out

    def bars(self, instrument_id: str, start: date, end: date) -> list[Bar]:
        rows = sorted(self._rows(instrument_id, start, end), key=lambda r: r.day)
        if self.is_derived(instrument_id):
            return self._derived_bars(instrument_id, rows)
        home = self._home_rows(instrument_id, rows) if instrument_id in self.home_tickers else None
        source = rows if home is None else home
        factor = self._later_split_factor(
            [r.day for r in rows], [(r.day, r.split) for r in source if r.split > 0]
        )
        ref = f"yahoo:{self.tickers.get(instrument_id)}"
        out = []
        for r in rows:
            f = factor[r.day]
            raw = (r.close * f).quantize(_P4, rounding=ROUND_HALF_EVEN)
            adj: Decimal | None = None
            if home is None and raw:
                adj = (r.adj_close / raw).quantize(_P8, rounding=ROUND_HALF_EVEN)
            elif home is not None:
                adj = self._home_adj_factor(home, r.day, f)
            vol = None if r.volume is None else (r.volume / f).quantize(_P0, ROUND_HALF_EVEN)
            where = f"{ref}:{r.day}" + (":regularMarketPrice" if r.from_metadata else "")
            out.append(Bar(instrument_id, r.day, raw, adj, vol, PROVIDER_ID, where))
        return out

    def _derived_bars(self, instrument_id: str, rows: list[YahooRow]) -> list[Bar]:
        """EUR closes of a share without EUR listing: home close / ECB rate of the same day."""
        if not rows:
            return []
        quoted = rows[-1].currency
        currency, unit = SUBUNITS.get(quoted or "", (quoted or "", 1))
        ticker = self.home_tickers[instrument_id]
        if not currency:
            raise ProviderError("data.error.fx_missing", f"{ticker}: unknown currency")
        if currency == "EUR":  # a EUR listing is no home listing; it belongs in ``ticker``
            raise ProviderError("data.error.fx_pair_not_modelled", f"{ticker}: EUR")
        if self._fx is None:
            raise ProviderError("data.error.fx_missing", f"EUR/{currency}: no FX provider")
        days = [r.day for r in rows]
        rates = {
            r.day: r.rate
            for r in self._fx_range(currency, min(days) - FX_LOOKBACK, max(days))
            if r.rate > 0  # the range starts early so that one day cannot come back empty
        }
        factor = self._later_split_factor(days, [(r.day, r.split) for r in rows if r.split > 0])
        out = []
        for r in rows:
            rate = rates.get(r.day)
            if rate is None:  # no rate of that very day: no price, never interpolated
                continue
            f = factor[r.day]
            quote = (r.close * f / unit).quantize(_P8, rounding=ROUND_HALF_EVEN)
            close = (quote / rate).quantize(_P4, rounding=ROUND_HALF_EVEN)
            if close <= 0:
                continue
            vol = None if r.volume is None else (r.volume / f).quantize(_P0, ROUND_HALF_EVEN)
            where = f"{DERIVED}:{ticker}:{r.day}:{quote}{currency}/ecb:{r.day}:{rate}"
            if r.from_metadata:
                where += ":regularMarketPrice"
            adj = self._home_adj_factor(rows, r.day, f)
            out.append(Bar(instrument_id, r.day, close, adj, vol, DERIVED, where))
        return out

    @staticmethod
    def _home_adj_factor(home: list[YahooRow], day: date, later: Decimal) -> Decimal | None:
        """``adj_factor`` of a EUR bar from the home listing: the dividend ratio
        ``Adj Close / Close`` of the last home day up to ``day`` (free of exchange rates),
        divided by the later splits."""
        for r in reversed(home):
            if r.day <= day and r.priced and r.close > 0:
                return (r.adj_close / r.close / later).quantize(_P8, rounding=ROUND_HALF_EVEN)
        return None

    def _rates(self, currency: str, days: list[date]) -> dict[date, tuple[date, Decimal]]:
        """Per day the latest ECB rate (units of ``currency`` per EUR) not after it."""
        if self._fx is None:
            raise ProviderError("data.error.fx_missing", f"EUR/{currency}: no FX provider")
        rates = self._fx_range(currency, min(days) - FX_LOOKBACK, max(days))
        out = {}
        for day in days:
            usable = [r for r in rates if day - FX_LOOKBACK <= r.day <= day and r.rate > 0]
            if not usable:
                raise ProviderError("data.error.fx_missing", f"EUR/{currency} {day}")
            best = max(usable, key=lambda r: r.day)
            out[day] = (best.day, best.rate)
        return out

    def _fx_range(self, currency: str, start: date, end: date) -> list[FxRate]:
        """ECB rates covering ``start``..``end``; one request serves many instruments."""
        assert self._fx is not None
        have = self._fx_memo.get(currency)
        if have is not None:
            if have[0] <= start and end <= have[1]:
                return have[2]
            start, end = min(start, have[0]), max(end, have[1])
        try:
            rates = self._fx.rates("EUR", currency, start, end)
        except ProviderError as exc:
            if exc.key not in RETRYABLE:
                raise
            self._sleep(self._backoff)
            rates = self._fx.rates("EUR", currency, start, end)
        self._fx_memo[currency] = (start, end, rates)
        return rates

    def _home_actions(
        self, instrument_id: str, listing: list[YahooRow], home: list[YahooRow] | None = None
    ) -> list[CorporateAction]:
        """Actions of the home listing from the first day of ``listing`` on. ``home`` given:
        no EUR listing, ``listing`` is the home listing itself."""
        provider = self.bar_provider_id(instrument_id)
        home = self._home_rows(instrument_id, listing) if home is None else home
        if not listing:
            return []
        first, ticker = listing[0].day, self.home_tickers[instrument_id]
        factor = self._later_split_factor(
            [r.day for r in home], [(r.day, r.split) for r in home if r.split > 0]
        )
        paid = [r for r in home if r.day >= first and r.dividend > 0]
        currency, unit, rates = "EUR", 1, {}
        if paid:
            quoted = paid[0].currency
            if not quoted:
                raise ProviderError("data.error.fx_missing", f"{ticker}: unknown currency")
            currency, unit = SUBUNITS.get(quoted, (quoted, 1))
            if currency != "EUR":
                rates = self._rates(currency, [r.day for r in paid])
        out = []
        for r in home:
            if r.day < first:
                continue
            ref = f"yahoo:{ticker}:{r.day}"
            if r.dividend > 0:
                amount = (r.dividend * factor[r.day] / unit).quantize(_P6, ROUND_HALF_EVEN)
                source = f"{ref}:dividend"
                value = amount
                if currency != "EUR":
                    rate_day, rate = rates[r.day]
                    value = (amount / rate).quantize(_P6, rounding=ROUND_HALF_EVEN)
                    source += f":{amount}{currency}/ecb:{rate_day}:{rate}"
                out.append(
                    CorporateAction(
                        instrument_id,
                        r.day,
                        CorporateActionKind.DIVIDEND,
                        value,
                        provider,
                        source,
                    )
                )
            if r.split > 0:
                out.append(
                    CorporateAction(
                        instrument_id,
                        r.day,
                        CorporateActionKind.SPLIT,
                        r.split,
                        provider,
                        f"{ref}:split",
                    )
                )
        return out

    def corporate_actions(
        self, instrument_id: str, start: date, end: date
    ) -> list[CorporateAction]:
        rows = sorted(self._rows(instrument_id, start, end), key=lambda r: r.day)
        if self.is_derived(instrument_id):
            return self._home_actions(instrument_id, rows, rows)
        if instrument_id in self.home_tickers:
            return self._home_actions(instrument_id, rows)
        factor = self._later_split_factor(
            [r.day for r in rows], [(r.day, r.split) for r in rows if r.split > 0]
        )
        ref = f"yahoo:{self.tickers.get(instrument_id)}"
        out = []
        for r in rows:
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
