"""Instruments added by the user and manual prices (#257), shared by REST and CLI."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import Engine

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.ledger import LedgerError
from foliosimlab.data.ecb import EcbFxProvider
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.listings import (
    GERMAN_SUFFIXES,
    Lookup,
    finished,
    recent_rows,
    suffix,
    usable_from,
)
from foliosimlab.data.ports import Bar, FundTaxType, FxProvider, InstrumentType, ProviderError
from foliosimlab.data.service import refresh
from foliosimlab.data.store import MANUAL, MarketStore
from foliosimlab.data.universe import adopt_listing, isin_is_valid, read_universe
from foliosimlab.data.update import DEFAULT_SINCE, yahoo_provider

# Countries whose shares pay in EUR; others need a home listing for correct dividend amounts.
EURO_AREA = frozenset(
    {"AT", "BE", "BG", "CY", "DE", "EE", "ES", "FI", "FR", "GR", "HR", "IE", "IT", "LT", "LU",
     "LV", "MT", "NL", "PT", "SI", "SK"}
)  # fmt: skip
EARLIEST = date(1970, 1, 1)


class InstrumentError(Exception):
    """``key`` is a message key for the UI; ``status`` the HTTP status."""

    def __init__(self, key: str, detail: str = "", status: int = 422) -> None:
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key = key
        self.detail = detail
        self.status = status


@dataclass(frozen=True)
class NewInstrument:
    isin: str
    name: str
    type: str  # equity | etf
    fund_tax_type: str | None = None
    dividend_country: str | None = None
    ticker: str | None = None  # EUR listing; None: manual prices only
    home_ticker: str | None = None  # home listing of a share


@dataclass(frozen=True)
class Added:
    instrument: Instrument
    bars: int
    warnings: list[str] = field(default_factory=list)  # message keys


def _validated(new: NewInstrument) -> Instrument:
    isin = new.isin.strip().upper()
    if not isin_is_valid(isin) or not isin.isascii() or not isin[:2].isalpha():
        raise InstrumentError("instrument.isin_invalid", isin)
    name = new.name.strip()
    if not name:
        raise InstrumentError("instrument.name_missing")
    if new.type not in (InstrumentType.EQUITY, InstrumentType.ETF):
        raise InstrumentError("instrument.type_invalid", new.type)
    kind = InstrumentType(new.type)
    fund = None
    if kind is InstrumentType.ETF:
        try:
            fund = FundTaxType(new.fund_tax_type or "")
        except ValueError:
            raise InstrumentError("instrument.fund_type_required") from None
    elif new.fund_tax_type:
        raise InstrumentError("instrument.fund_type_not_allowed")
    country = (new.dividend_country or "").strip().upper() or None
    if country and (len(country) != 2 or not (country.isascii() and country.isalpha())):
        raise InstrumentError("instrument.country_invalid", country)
    ticker = (new.ticker or "").strip() or None
    home = (new.home_ticker or "").strip() or None
    if home and not ticker:
        raise InstrumentError("instrument.home_without_ticker")
    if (
        ticker
        and not home
        and kind is InstrumentType.EQUITY
        and (country or isin[:2]) not in EURO_AREA
    ):
        raise InstrumentError("instrument.home_ticker_required")
    tickers = {k: v for k, v in (("yahoo", ticker), ("yahoo_home", home)) if v}
    return Instrument(
        isin, name, "EUR", kind, isin, fund,
        tickers, country if kind is InstrumentType.EQUITY else None, user_added=True,
    )  # fmt: skip


def _existing(engine: Engine, isin: str) -> Instrument | None:
    """The stored instrument of a re-add; starter or already used ones cannot be changed."""
    starter = {i.id for i in read_universe()} | {i.isin for i in read_universe()}
    if isin in starter:
        raise InstrumentError("instrument.exists", isin, 409)
    old = InstrumentMaster(engine).get(isin)
    if old is None:
        return None
    try:
        LedgerService(engine).get_instrument(isin)
    except LedgerError:
        return old
    raise InstrumentError("instrument.in_use", isin, 409)


def _check_listing(
    inst: Instrument, lookup: Lookup, fx: FxProvider, today: date
) -> tuple[date | None, list[str]]:
    """Both tickers must deliver daily bars; returns ``data_from`` and warnings."""
    ticker, home = inst.tickers["yahoo"], inst.tickers.get("yahoo_home")
    try:
        _, currency = recent_rows(lookup.history, ticker, today)
    except ProviderError as exc:
        raise InstrumentError(
            "instrument.ticker_no_data" if exc.key == "data.error.no_data" else exc.key, ticker
        ) from exc
    if currency != "EUR":
        raise InstrumentError("instrument.ticker_not_eur", f"{ticker}: {currency}")
    warnings: list[str] = []
    try:
        if home:
            _, home_currency = recent_rows(lookup.history, home, today)
            start = usable_from(
                finished(lookup.history, ticker, DEFAULT_SINCE, today),
                finished(lookup.history, home, DEFAULT_SINCE, today),
                fx,
                home_currency,
                today,
            )
            if start:
                warnings.append("instrument.warning.history_cut")
            return start, warnings
    except ProviderError as exc:
        keys = {"data.error.no_data": "instrument.home_no_data"}
        raise InstrumentError(keys.get(exc.key, exc.key), f"{home}: {exc.detail}") from exc
    if suffix(ticker) in GERMAN_SUFFIXES and not inst.id.startswith("DE"):
        rows = lookup.history(ticker, DEFAULT_SINCE, today)
        if any(r.dividend > 0 for r in rows):
            warnings.append("instrument.warning.dividends_unverified")
    return None, warnings


def add(
    engine: Engine,
    store: MarketStore,
    new: NewInstrument,
    lookup: Lookup,
    fx: FxProvider | None = None,
    today: date | None = None,
) -> Added:
    """Check and store an instrument, then load its history. Re-adding replaces an unused one."""
    fx = fx or EcbFxProvider()
    today = today or date.today()
    inst = _validated(new)
    old = _existing(engine, inst.id)
    warnings: list[str] = []
    if "yahoo" in inst.tickers:
        start, warnings = _check_listing(inst, lookup, fx, today)
        inst = Instrument(**{**inst.__dict__, "data_from": start})
    adopt_listing(engine, store, old, inst)
    if old is not None and (old.tickers != inst.tickers or old.data_from != inst.data_from):
        store.retire(inst.id, ["yahoo"])
    if "yahoo" in inst.tickers and store.bars(inst.id, MANUAL):
        # Left in place they would fill the gaps of the market data and could not be deleted.
        store.retire(inst.id, [MANUAL])
        warnings.append("instrument.warning.manual_retired")
    InstrumentMaster(engine).upsert(inst)
    bars = 0
    if "yahoo" in inst.tickers:
        provider = yahoo_provider([inst], fx, lookup.history)
        try:
            refresh(provider, store, engine, inst.id, DEFAULT_SINCE, today)
        except ProviderError:  # logged; shown in the data status, retried by the next update
            warnings.append("instrument.warning.update_failed")
        bars = len(store.bar_dates(inst.id))
    return Added(inst, bars, warnings)


def _manual_instrument(engine: Engine, store: MarketStore, instrument_id: str) -> None:
    inst = InstrumentMaster(engine).get(instrument_id)
    if inst is None:
        raise InstrumentError("instrument.unknown", instrument_id, 404)
    if not accepts_manual_prices(store, inst):
        raise InstrumentError("instrument.has_market_data", instrument_id, 409)


def accepts_manual_prices(store: MarketStore, inst: Instrument) -> bool:
    """Only a user's instrument without market data from a provider or import."""
    return inst.user_added and all(b.provider == MANUAL for b in store.bars(inst.id))


def set_price(
    engine: Engine,
    store: MarketStore,
    instrument_id: str,
    day: date,
    price: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Store (or correct) the EUR close of one day, marked as manual. No factor is assumed."""
    _manual_instrument(engine, store, instrument_id)
    at = now()
    if not EARLIEST <= day <= at.astimezone().date():
        raise InstrumentError("instrument.date_invalid", day.isoformat())
    try:
        value = Decimal(price)
    except InvalidOperation:
        raise InstrumentError("instrument.price_invalid", price) from None
    exponent = value.as_tuple().exponent
    if (
        not value.is_finite()
        or not 0 < value < Decimal("1e9")
        or (isinstance(exponent, int) and exponent < -8)
    ):
        raise InstrumentError("instrument.price_invalid", price)
    bar = Bar(instrument_id, day, value, None, None, MANUAL, f"{MANUAL}:{at.isoformat()}")
    store.write_bars([bar], at)


def delete_price(engine: Engine, store: MarketStore, instrument_id: str, day: date) -> None:
    _manual_instrument(engine, store, instrument_id)
    store.delete_bar(MANUAL, instrument_id, day)
