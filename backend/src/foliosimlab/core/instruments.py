"""Instruments and portfolios (pure domain objects)."""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

BASE_CURRENCY = "EUR"


def simulatable(currency: str) -> bool:
    """Whether an instrument quoted in ``currency`` can be traded (no FX conversion modelled)."""
    return currency == BASE_CURRENCY


class InstrumentType(StrEnum):
    STOCK = "stock"
    ETF = "etf"


class FundType(StrEnum):
    """Fund class for the German partial exemption (InvStG § 20); tax logic lives in ``tax/``."""

    EQUITY = "equity"
    MIXED = "mixed"
    REAL_ESTATE = "real_estate"  # mainly domestic real estate
    REAL_ESTATE_FOREIGN = "real_estate_foreign"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Instrument:
    id: str  # internal id, stable across tickers/ISIN changes
    type: InstrumentType
    currency: str
    isin: str | None = None
    ticker: str | None = None
    fund_type: FundType | None = None  # only meaningful for ETFs
    dividend_country: str | None = None  # ISO 3166 alpha-2 source country; None = unknown


@dataclass(frozen=True, slots=True)
class Portfolio:
    id: str
    name: str
    created_at: datetime
    start_date: date
    base_currency: str = BASE_CURRENCY
    strategy_ref: str | None = None
    allow_negative_cash: bool = False
