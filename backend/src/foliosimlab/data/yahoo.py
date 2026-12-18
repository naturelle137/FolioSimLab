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
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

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


History = Callable[[str, date, date], list[YahooRow]]


def _dec(value: Any, quantum: Decimal) -> Decimal:
    return D(repr(float(value))).quantize(quantum, rounding=ROUND_HALF_EVEN)


def yfinance_history(ticker: str, start: date, end: date) -> list[YahooRow]:
    """Default backend: one ``yfinance`` request. Translates failures to ``ProviderError``."""
    import pandas as pd
    import yfinance as yf
    from yfinance.exceptions import YFRateLimitError

    try:
        df = yf.Ticker(ticker).history(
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
    rows = []
    for ts, r in df.iterrows():
        if pd.isna(r["Close"]) or pd.isna(r["Adj Close"]):
            continue
        rows.append(
            YahooRow(
                day=ts.date(),
                close=_dec(r["Close"], _P8),
                adj_close=_dec(r["Adj Close"], _P8),
                volume=None if pd.isna(r["Volume"]) else _dec(r["Volume"], _P0),
                dividend=_dec(r.get("Dividends", 0) or 0, _P8),
                split=_dec(r.get("Stock Splits", 0) or 0, _P8),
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
    ) -> None:
        self.tickers = tickers
        self.currencies = currencies or {}
        self._history = history
        self._max_attempts = max_attempts
        self._backoff = backoff_seconds
        self._min_interval = 60.0 / rate_limit_per_minute
        self._sleep = sleep
        self._clock = clock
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
            try:
                rows = self._history(ticker, start, end)
                break
            except ProviderError as exc:
                if exc.key not in RETRYABLE or attempt == self._max_attempts:
                    raise
                self._sleep(self._backoff * 2 ** (attempt - 1))
        if not rows:
            raise ProviderError("data.error.no_data", f"{ticker} {start}..{end}")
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
            out.append(Bar(instrument_id, r.day, raw, adj, vol, PROVIDER_ID, f"{ref}:{r.day}"))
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
