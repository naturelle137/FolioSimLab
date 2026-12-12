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
class SpinOff(LedgerEvent):
    """Abspaltung: every lot of ``instrument_id`` receives ``ratio`` child shares per parent share.

    ``cost_share`` (0..1) of each lot's cost basis moves to the child lot, which keeps the
    parent lot's acquisition date; no cash flows. The child is priced in the lot currency.
    """

    instrument_id: str
    child_instrument_id: str
    ratio: Decimal
    cost_share: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class StockMerger(LedgerEvent):
    """Aktientausch: all lots of ``instrument_id`` become ``ratio`` shares of ``new_instrument_id``.

    The new lots carry the old lots' cost basis, acquisition date and FIFO order (§ 20 Abs. 4a
    Satz 1 EStG). Whole shares only: the fractional entitlement of the whole position is settled
    at ``fraction_price`` per new share. ``cash_per_share`` is an additional cash consideration
    per old share. Both cash parts are credited in ``currency``.
    """

    instrument_id: str
    new_instrument_id: str
    ratio: Decimal
    cash_per_share: Decimal = Decimal(0)
    fraction_price: Decimal | None = None
    currency: str = "EUR"


@dataclass(frozen=True, slots=True, kw_only=True)
class Delisting(LedgerEvent):
    """The whole position is closed at ``settlement_price`` per share (0: worthless)."""

    instrument_id: str
    settlement_price: Decimal
    currency: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CashMerger(LedgerEvent):
    """The whole position is bought out for ``cash_per_share``."""

    instrument_id: str
    cash_per_share: Decimal
    currency: str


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
        SpinOff,
        StockMerger,
        Delisting,
        CashMerger,
        TaxPaid,
        TaxRefund,
        InterestPaid,
    )
}
