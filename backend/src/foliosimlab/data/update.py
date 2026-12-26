"""One-shot data update: starter universe -> instrument master -> Yahoo bars + ECB FX."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Engine

from foliosimlab.data.ecb import EcbFxProvider
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import FxProvider, MarketDataProvider, ProviderError, bar_provider_id
from foliosimlab.data.service import log_provider_error, refresh
from foliosimlab.data.store import DERIVED, MANUAL, MarketStore
from foliosimlab.data.universe import load_universe, read_universe
from foliosimlab.data.yahoo import History, YahooProvider, yfinance_history
from foliosimlab.tax.engine import START_PRICE_LATEST

DEFAULT_SINCE = date(2010, 1, 1)
OVERLAP_DAYS = 7  # refetch the tail so late corrections replace cached rows


@dataclass
class UpdateError:
    subject: str  # instrument id or "EUR/<quote>"
    message_key: str
    detail: str


@dataclass
class UpdateProgress:
    """Mutable progress shared between the worker and API polling."""

    state: str = "idle"  # idle | running | done
    total: int = 0
    done: int = 0
    current: str | None = None
    errors: list[UpdateError] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


def yahoo_provider(
    instruments: list[Instrument], fx: FxProvider, history: History = yfinance_history
) -> YahooProvider:
    """The Yahoo adapter configured for ``instruments`` (tickers, home listings, data start)."""
    return YahooProvider(
        {i.id: i.tickers["yahoo"] for i in instruments if "yahoo" in i.tickers},
        {i.id: i.currency for i in instruments},
        history=history,
        home_tickers={
            i.id: i.tickers["yahoo_home"] for i in instruments if "yahoo_home" in i.tickers
        },
        data_from={i.id: i.data_from for i in instruments if i.data_from},
        fx=fx,
    )


def default_providers(engine: Engine | None = None) -> tuple[MarketDataProvider, FxProvider]:
    """Providers for the starter universe and, with an ``engine``, the user's instruments."""
    added = [] if engine is None else [i for i in InstrumentMaster(engine).list() if i.user_added]
    fx = EcbFxProvider()
    return yahoo_provider(read_universe() + added, fx), fx


def update_all(
    engine: Engine,
    store: MarketStore,
    market: MarketDataProvider,
    fx: FxProvider,
    today: date,
    since: date = DEFAULT_SINCE,
    progress: UpdateProgress | None = None,
    now: datetime | None = None,
    only: set[str] | None = None,
    skip: set[str] | None = None,
) -> UpdateProgress:
    """Load the starter universe and refresh bars (also of the user's instruments) and FX
    rates. Failures are collected per subject (and logged to ``provider_errors``) so one bad
    ticker never stops the rest.
    ``only`` restricts the refresh to those instrument ids (and the FX pairs they need);
    ``skip`` leaves out instrument ids and ``EUR/<quote>`` pairs (a retry)."""
    progress = UpdateProgress() if progress is None else progress
    now = datetime.now(UTC) if now is None else now
    load_universe(engine, store=store)
    instruments = [
        i
        for i in InstrumentMaster(engine).list()
        if (only is None or i.id in only)
        # the others have manual prices only
        and (not i.user_added or "yahoo" in i.tickers or "yahoo_home" in i.tickers)
    ]
    fx_pid = fx.capabilities().provider_id
    quotes = sorted({i.currency for i in instruments} - {"EUR"})
    skip = skip or set()
    instruments = [i for i in instruments if i.id not in skip]
    quotes = [q for q in quotes if f"EUR/{q}" not in skip]
    progress.total = len(instruments) + len(quotes)
    progress.done, progress.errors, progress.state = 0, [], "running"

    for inst in instruments:
        progress.current = inst.id
        # the overlap must hit this provider's own bars, not later ones of another source
        own = [b.day for b in store.bars(inst.id, bar_provider_id(market, inst.id))]
        days = own or store.bar_dates(inst.id)
        start = max(since, days[-1] - timedelta(days=OVERLAP_DAYS)) if days else since
        # The Vorabpauschale needs the price at the start of its year (§ 18 Abs. 1 InvStG),
        # in January still that of the year before. A first fetch reaches back to ``since``; a
        # history that began with typed-in or another source's prices is filled from 1 January.
        year = today.year - (today.month == 1)
        late_history = bool(days) and days[0] > date(year, *START_PRICE_LATEST)
        if late_history and (not own or store.bars(inst.id, MANUAL)):
            start = min(start, max(since, date(year, 1, 1)))
        if bar_provider_id(market, inst.id) == DERIVED:
            # A day without an ECB rate has no close; the rate may be published (or corrected)
            # later, so the whole history is derived again, which also fills such old days.
            start = since
        try:
            refresh(market, store, engine, inst.id, start, today, now)
        except ProviderError as exc:  # already logged by refresh
            progress.errors.append(UpdateError(inst.id, exc.key, exc.detail))
        progress.done += 1

    for quote in quotes:
        progress.current = f"EUR/{quote}"
        known = [r.day for r in store.fx_rates("EUR", quote)]
        start = max(since, max(known) - timedelta(days=OVERLAP_DAYS)) if known else since
        try:
            store.write_fx(fx.rates("EUR", quote, start, today), now)
        except ProviderError as exc:
            log_provider_error(engine, fx_pid, None, exc, now)
            progress.errors.append(UpdateError(f"EUR/{quote}", exc.key, exc.detail))
        progress.done += 1

    progress.current, progress.state = None, "done"
    return progress
