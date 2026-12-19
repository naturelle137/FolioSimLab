"""Look up, check and suggest the listings of an instrument a user adds (#257).

Nothing here stores anything. ``history`` and ``search`` are the two calls to Yahoo, so tests
run without network.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from foliosimlab.data.ports import FxProvider, ProviderError
from foliosimlab.data.yahoo import SUBUNITS, History, YahooRow, finished_rows, yfinance_history

Search = Callable[[str], list[dict[str, Any]]]

# Yahoo symbol suffixes of venues that quote in EUR, preferred first (Xetra, Frankfurt).
EUR_SUFFIXES = ("DE", "F", "AS", "PA", "MI", "VI", "MC", "BR", "LS", "HE", "IR", "MU", "DU",
                "SG", "HM", "BE")  # fmt: skip
GERMAN_SUFFIXES = ("DE", "F", "MU", "DU", "SG", "HM", "BE")
VERIFY_DAYS = 30
MIN_BARS = 5  # daily bars within VERIFY_DAYS
# A EUR close further than this from the converted home close is not the same share's price.
MAX_DEVIATION = Decimal("0.2")
RECENT = timedelta(days=90)  # a deviation this recent rejects the listing


def yfinance_search(query: str) -> list[dict[str, Any]]:
    import yfinance as yf

    try:
        return list(yf.Search(query, max_results=25).quotes)
    except Exception as exc:  # yfinance raises many types
        raise ProviderError("data.error.network", str(exc)) from exc


@dataclass(frozen=True)
class Lookup:
    history: History = yfinance_history
    search: Search = yfinance_search


@dataclass(frozen=True)
class Candidate:
    ticker: str
    name: str
    exchange: str


@dataclass(frozen=True)
class Suggestion:
    name: str | None = None
    type: str | None = None  # equity | etf
    listings: list[Candidate] = field(default_factory=list)  # EUR venues
    home: list[Candidate] = field(default_factory=list)  # home listing (shares)


def suffix(ticker: str) -> str:
    return ticker.rsplit(".", 1)[1] if "." in ticker else ""


def _candidate(hit: dict[str, Any]) -> Candidate:
    return Candidate(
        str(hit["symbol"]),
        str(hit.get("longname") or hit.get("shortname") or hit["symbol"]),
        str(hit.get("exchDisp") or hit.get("exchange") or ""),
    )


def suggest(isin: str, search: Search) -> Suggestion:
    """Yahoo symbols for an ISIN. The search by ISIN names the main listing only, so the other
    venues are searched by name. Share classes can share a name: the user picks and checks."""
    kinds = {"EQUITY": "equity", "ETF": "etf"}
    hits = [h for h in search(isin) if h.get("symbol") and h.get("quoteType") in kinds]
    hits = [h for h in hits if not str(h["symbol"]).startswith(isin)]
    if not hits:
        return Suggestion()
    main = _candidate(hits[0])
    kind = kinds[hits[0]["quoteType"]]
    queries = [main.name, main.ticker.split(".")[0]]
    found: dict[str, Candidate] = {}
    for hit in hits + [h for q in queries for h in search(q)]:
        if hit.get("symbol") and hit.get("quoteType") in kinds:
            found.setdefault(str(hit["symbol"]), _candidate(hit))
    listings = sorted(
        (c for c in found.values() if suffix(c.ticker) in EUR_SUFFIXES),
        key=lambda c: (EUR_SUFFIXES.index(suffix(c.ticker)), c.ticker),
    )
    home = [main] if kind == "equity" and suffix(main.ticker) not in EUR_SUFFIXES else []
    return Suggestion(main.name, kind, listings, home)


def recent_rows(history: History, ticker: str, today: date) -> tuple[list[YahooRow], str]:
    """The last daily closes of ``ticker`` and its quote currency; too few raise."""
    rows = history(ticker, today - timedelta(days=VERIFY_DAYS), today)
    priced = [r for r in rows if r.priced]
    currency = priced[-1].currency if priced else None
    if len(priced) < MIN_BARS or not currency:
        raise ProviderError("data.error.no_data", ticker)
    return priced, currency


def usable_from(
    listing: list[YahooRow], home: list[YahooRow], fx: FxProvider, currency: str, today: date
) -> date | None:
    """First day from which the EUR listing agrees with the home listing (None: always).

    Both histories are split-adjusted, so the closes compare directly after conversion at the
    ECB rate. The result is the start of the month after the last day that deviates by more
    than :data:`MAX_DEVIATION`; a recent deviation raises ``instrument.listing_mismatch``.
    """
    currency, unit = SUBUNITS.get(currency, (currency, 1))
    converted = {r.day: r.close / unit for r in home if r.priced and r.close > 0}
    days = [r for r in listing if r.priced and r.day in converted]
    if not days:
        raise ProviderError("instrument.listing_mismatch", "no common trading days")
    if currency != "EUR":
        rates = {
            r.day: r.rate
            for r in fx.rates("EUR", currency, days[0].day - timedelta(days=7), days[-1].day)
        }
        converted = {d: v / rates[d] for d, v in converted.items() if rates.get(d)}
    bad = [
        r.day
        for r in days
        if r.day in converted and abs(r.close / converted[r.day] - 1) > MAX_DEVIATION
    ]
    if not bad:
        return None
    last = max(bad)
    if last > today - RECENT:
        raise ProviderError("instrument.listing_mismatch", str(last))
    return (last.replace(day=1) + timedelta(days=32)).replace(day=1)


def finished(history: History, ticker: str, start: date, end: date) -> list[YahooRow]:
    """The priced rows of finished trading days."""
    return finished_rows(history(ticker, start, end), datetime.now(UTC))
