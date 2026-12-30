"""Immutable ledger events: the economic truth of a portfolio.

``sequence`` is assigned by the store when an event is recorded (1-based, per
portfolio, gap-free); freshly built events carry ``sequence=0``.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from foliosimlab.core.money import Money

# ``data_ref`` of a corporate action: ``action:<provider>:<instrument>:<ex-date>:<kind>``.
ACTION_REF_PREFIX = "action:"


def parse_ref(ref: object) -> tuple[str, date, str] | None:
    """(instrument, ex-date, kind) of an action's ``data_ref``; ``None`` for any other."""
    if not isinstance(ref, str) or not ref.startswith(ACTION_REF_PREFIX):
        return None
    head, day, kind = ref.rsplit(":", 2)
    return head.split(":", 2)[2], date.fromisoformat(day), kind


# ``source`` of an event: the simulation books it (an estimate) or the user recorded it from the
# broker's statements (#360).
SOURCE_SIM = "sim"
SOURCE_REAL = "real"


@dataclass(frozen=True, slots=True, kw_only=True)
class LedgerEvent:
    portfolio_id: str
    event_time: datetime  # timezone-aware
    sequence: int = 0
    causation_id: str | None = None
    decision_id: str | None = None
    data_ref: str | None = None  # reference to the market-data observation used
    source: str = SOURCE_SIM


# ``causation_id`` of a real purchase that is a savings-plan execution (#381).
SAVINGS_PLAN_CAUSE = "real:savings_plan"


def effective_day(e: LedgerEvent) -> date:
    """The day an event counts for: the ex-date of a corporate action, however late it was
    booked; else the day it was booked."""
    key = parse_ref(e.data_ref)
    return e.event_time.date() if key is None else key[1]


@dataclass(frozen=True, slots=True, kw_only=True)
class Deposit(LedgerEvent):
    amount: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class Withdrawal(LedgerEvent):
    amount: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class TransferIn(LedgerEvent):
    """Opening position taken over from an existing depot: one FIFO lot, no cash moves.

    ``cost`` is the user's average acquisition cost of the whole position (fees included),
    ``value`` its market value at ``price`` on the booking day: an external inflow for the
    performance, not a return. ``acquired_on`` ``None``: unknown, before the start date.
    ``tradable`` False: held and valued, never sold by the simulation.
    """

    instrument_id: str
    quantity: Decimal
    cost: Money
    value: Money
    price: Decimal
    acquired_on: date | None = None
    tradable: bool = True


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
    withholding: Money  # foreign withholding tax; credit: tax/withholding.py
    net: Money
    # Booked after the ex-date was simulated (else ``None``): the ex-date, and the
    # distribution per unit of the lots acquired before it, in today's share units.
    acquired_before: date | None = None
    per_unit: Decimal | None = None
    # A real distribution confirmed after its ex-date's year (#401): the year whose
    # Vorabpauschale already deducted it, so no other year deducts it again.
    vorab_year: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Split(LedgerEvent):
    """``numerator`` new shares per ``denominator`` old ones (4:1 split: 4, 1).

    ``acquired_before`` (a split booked after its ex-date): only lots acquired before that
    day are multiplied; later ones were bought in post-split units already.
    """

    instrument_id: str
    numerator: int
    denominator: int
    acquired_before: date | None = None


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
    acquired_before: date | None = None  # booked late: later lots receive nothing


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
class Vorabpauschale(LedgerEvent):
    """The advance lump sum of one fund for calendar year ``year``, as taxed (§ 18 InvStG).

    No money moves. A replay applies these records instead of calculating again, so prices
    added or corrected later change neither the tax state nor the deduction at a sale (§ 19
    Abs. 1 InvStG). ``lots``: (lot id, amount) of every lot held, also 0; the lot id is the
    ledger's (from the sequence of the event that opened the lot). ``amount`` is their sum,
    before Teilfreistellung. The prices are ``None`` for a position without a market price
    that cannot be sold (not modelled, amount 0).
    """

    instrument_id: str
    year: int
    amount: Money
    lots: tuple[tuple[int, Decimal], ...]
    start_price: Decimal | None = None
    end_price: Decimal | None = None
    start_price_day: date | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class InterestPaid(LedgerEvent):
    amount: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class Reversal(LedgerEvent):
    """Cancels the event with sequence ``reverses``; both stay in the journal (#360).

    ``event_time`` is that of the cancelled event, so every view of that day and later ones
    replays without it. A replay leaves the cancelled event out (:func:`effective`): lots,
    cash, realised results and tax pots follow from the remaining events. No money moves.
    """

    reverses: int
    reason: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionCorrection(LedgerEvent):
    """The depot statement of the broker differs from the ledger: set the position right (#380).

    ``quantity`` and ``cost`` are signed changes of the units held and of the total cost basis
    (fees included). No cash moves and no sale is recorded: what the broker did to cause the
    difference (a sale, a transfer) is booked as that trade if it matters for the tax. Added
    units form one lot acquired on the booking day; removed units leave the oldest lots first with
    their cost; what remains of ``cost`` is spread over the remaining lots by their units.
    """

    instrument_id: str
    quantity: Decimal
    cost: Money


EVENT_TYPES: dict[str, type[LedgerEvent]] = {
    t.__name__: t
    for t in (
        Deposit,
        Withdrawal,
        TransferIn,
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
        Vorabpauschale,
        Reversal,
        PositionCorrection,
    )
}

# What the tax engine books itself: never its input.
TAX_BOOKINGS = (TaxPaid, TaxRefund, Vorabpauschale)


def voided(events: Iterable[LedgerEvent]) -> set[int]:
    """Sequences cancelled by a :class:`Reversal`."""
    return {e.reverses for e in events if isinstance(e, Reversal)}


def effective(events: Iterable[LedgerEvent]) -> list[LedgerEvent]:
    """What a replay applies: cancelled events and the reversals themselves left out, in
    time order (the sequence breaks ties). A booking on a past day sorts into its day."""
    events = list(events)
    gone = voided(events)
    keep = [e for e in events if e.sequence not in gone and not isinstance(e, Reversal)]
    return sorted(keep, key=lambda e: (e.event_time, e.sequence))
