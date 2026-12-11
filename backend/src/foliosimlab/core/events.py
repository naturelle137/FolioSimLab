"""Immutable ledger events: the economic truth of a portfolio.

``sequence`` is assigned by the store when an event is recorded (1-based, per
portfolio, gap-free); freshly built events carry ``sequence=0``.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from foliosimlab.core.money import Money


@dataclass(frozen=True, slots=True, kw_only=True)
class LedgerEvent:
    portfolio_id: str
    event_time: datetime  # timezone-aware
    sequence: int = 0
    causation_id: str | None = None
    decision_id: str | None = None
    data_ref: str | None = None  # reference to the market-data observation used


@dataclass(frozen=True, slots=True, kw_only=True)
class Deposit(LedgerEvent):
    amount: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class Withdrawal(LedgerEvent):
    amount: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class Buy(LedgerEvent):
    instrument_id: str
    quantity: Decimal
    price: Decimal  # per unit, raw (unadjusted)
    currency: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Sell(LedgerEvent):
    instrument_id: str
    quantity: Decimal
    price: Decimal
    currency: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Fee(LedgerEvent):
    amount: Money
    instrument_id: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DividendPaid(LedgerEvent):
    instrument_id: str
    gross: Money
    withholding: Money  # placeholder: foreign withholding tax, credit is not modelled
    net: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class Split(LedgerEvent):
    """``numerator`` new shares per ``denominator`` old ones (4:1 split: 4, 1)."""

    instrument_id: str
    numerator: int
    denominator: int


@dataclass(frozen=True, slots=True, kw_only=True)
class TaxPaid(LedgerEvent):
    amount: Money
    kind: str = "tax"


@dataclass(frozen=True, slots=True, kw_only=True)
class TaxRefund(LedgerEvent):
    amount: Money
    kind: str = "tax"


@dataclass(frozen=True, slots=True, kw_only=True)
class InterestPaid(LedgerEvent):
    amount: Money


EVENT_TYPES: dict[str, type[LedgerEvent]] = {
    t.__name__: t
    for t in (
        Deposit,
        Withdrawal,
        Buy,
        Sell,
        Fee,
        DividendPaid,
        Split,
        TaxPaid,
        TaxRefund,
        InterestPaid,
    )
}
