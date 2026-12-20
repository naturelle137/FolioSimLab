"""Provider ports and the plain data types that cross them.

Providers fetch; they never decide domain semantics. Every row that leaves a
provider carries its provider id and a source reference so that provenance
survives into the Parquet cache.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol, runtime_checkable


class InstrumentType(StrEnum):
    EQUITY = "equity"
    ETF = "etf"
    FUND = "fund"
    BOND = "bond"
    OTHER = "other"


class FundTaxType(StrEnum):
    """Fund classes of InvStG section 20 (Teilfreistellung); rates live in ``tax/``."""

    EQUITY_FUND = "equity_fund"  # Aktienfonds, InvStG section 2 (6)
    MIXED_FUND = "mixed_fund"  # Mischfonds, InvStG section 2 (7)
    REAL_ESTATE_FUND = "real_estate_fund"  # Immobilienfonds, InvStG section 2 (9)
    FOREIGN_REAL_ESTATE_FUND = "foreign_real_estate_fund"
    OTHER_FUND = "other_fund"  # no Teilfreistellung


@dataclass(frozen=True)
class ProviderCapabilities:
    provider_id: str
    has_delisted: bool
    has_corporate_actions: bool
    has_publication_timestamp: bool
    redistribution_allowed: bool
    licence_id: str
    rate_limit_per_minute: int | None = None  # None: not rate limited


@dataclass(frozen=True)
class InstrumentRef:
    instrument_id: str
    currency: str
    isin: str | None = None
    ticker: str | None = None  # provider specific symbol


@dataclass(frozen=True)
class Bar:
    """One daily bar. ``close`` is the raw (unadjusted) price.

    ``adj_factor`` multiplies the raw close to give the adjusted close; None if
    the provider does not deliver one (never invented).
    """

    instrument_id: str
    day: date
    close: Decimal
    adj_factor: Decimal | None
    volume: Decimal | None
    provider: str
    source_ref: str


class CorporateActionKind(StrEnum):
    DIVIDEND = "dividend"  # value = gross cash per share, instrument currency
    SPLIT = "split"  # value = new shares per old share (2 = 2-for-1)
    SPIN_OFF = "spin_off"  # value = child shares per parent share; needs child + cost_share
    DELISTING = "delisting"  # value = settlement price per share (0 = worthless)
    CASH_MERGER = "cash_merger"  # value = cash per share, instrument currency
    STOCK_MERGER = "stock_merger"  # value = new shares per old share; needs new instrument


@dataclass(frozen=True)
class CorporateAction:
    instrument_id: str
    ex_date: date
    kind: CorporateActionKind
    value: Decimal
    provider: str
    source_ref: str
    # spin-off only (never invented): child instrument and the share (0..1) of the parent's
    # cost basis allocated to it; ``None`` when the source does not say.
    # (stock merger: ``child_instrument_id`` is the new instrument)
    child_instrument_id: str | None = None
    cost_share: Decimal | None = None
    # stock merger only: additional cash per old share and price per new share for fractional
    # entitlements; ``None`` when the source does not say.
    cash_per_share: Decimal | None = None
    fraction_price: Decimal | None = None


def effective_actions(actions: Iterable[CorporateAction]) -> list[CorporateAction]:
    """The actions that take effect, by (ex-date, kind): several providers reporting the same
    action count once, the provider with the smallest id winning. Every consumer of stored
    corporate actions that adjusts or adds them up goes through this."""
    out: dict[tuple[date, str], CorporateAction] = {}
    for a in sorted(actions, key=lambda a: (a.ex_date, a.kind.value, a.provider)):
        out.setdefault((a.ex_date, a.kind.value), a)
    return list(out.values())


@dataclass(frozen=True)
class FxRate:
    base: str
    quote: str
    day: date
    rate: Decimal  # units of ``quote`` per one ``base``
    provider: str
    source_ref: str


@runtime_checkable
class MarketDataProvider(Protocol):
    def capabilities(self) -> ProviderCapabilities: ...

    def instruments(self) -> list[InstrumentRef]: ...

    def bars(self, instrument_id: str, start: date, end: date) -> list[Bar]: ...

    def corporate_actions(
        self, instrument_id: str, start: date, end: date
    ) -> list[CorporateAction]: ...


def bar_provider_id(provider: MarketDataProvider, instrument_id: str) -> str:
    """The provider id the bars and actions of ``instrument_id`` are stored under.

    Usually the provider's own id; an adapter that derives some instruments' prices says so
    with ``bar_provider_id(instrument_id)``, so that they stay apart from real quotes.
    """
    own = getattr(provider, "bar_provider_id", None)
    return str(own(instrument_id)) if callable(own) else provider.capabilities().provider_id


@runtime_checkable
class FxProvider(Protocol):
    def capabilities(self) -> ProviderCapabilities: ...

    def rates(self, base: str, quote: str, start: date, end: date) -> list[FxRate]: ...


@dataclass(frozen=True)
class Observation:
    """One point-in-time fact about an entity (e.g. a fundamental or macro value).

    ``observed_at`` is the period/instant the value describes; ``available_at``
    is when it became publicly knowable. A restatement is a new row with the
    same ``observed_at`` and a later ``available_at``; rows are never overwritten.
    Both timestamps are timezone-aware. ``value`` is a ``Decimal`` (numbers,
    never floats) or a ``str``; ``unit`` is a currency code or unit label.
    """

    entity_id: str
    field: str
    value: Decimal | str
    unit: str | None
    observed_at: datetime
    available_at: datetime
    source: str
    source_ref: str
    fetched_at: datetime


@runtime_checkable
class FundamentalProvider(Protocol):
    def capabilities(self) -> ProviderCapabilities: ...

    def observations(self, entity_id: str, start: date, end: date) -> list[Observation]:
        """Observations with ``observed_at`` in ``[start, end]``, all known revisions."""
        ...


class ProviderError(Exception):
    """Provider failure; ``key`` is the i18n message key shown to users."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key = key
        self.detail = detail
