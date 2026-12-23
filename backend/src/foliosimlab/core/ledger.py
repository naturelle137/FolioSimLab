"""Materialised ledger state: cash, FIFO tax lots, realised P/L.

State is a pure function of the event sequence (``LedgerState.replay``); the
persistence layer must reproduce it bit-exactly, incrementally or by rebuild.

Tax-relevant lot semantics (FIFO, partial sells, split adjustment) follow the
German rule that identical securities in one custody account are sold in the
order of acquisition (§ 20 Abs. 4 Satz 7 EStG).

Order fees: a ``Fee`` carrying an ``instrument_id`` that follows an order (Buy, Sell,
Delisting, CashMerger) of the same instrument and currency - only tax events may sit
in between - belongs to that order. A buy fee is part of the lot's acquisition cost
(§ 20 Abs. 4 Satz 1 EStG: "Anschaffungskosten" incl. Anschaffungsnebenkosten), a sell fee
reduces the proceeds ("Aufwendungen, die im unmittelbaren sachlichen Zusammenhang mit dem
Veräußerungsgeschäft stehen"); see BMF, "Einzelfragen zur Abgeltungsteuer" (Rz. 92 f. of the
letter of 19.05.2022, as amended). Sell fees are spread over the consumed lots pro rata
(cents, half-even, remainder on the last lot). Any other fee (no instrument, e.g. custody)
only reduces cash: § 20 Abs. 9 EStG (Werbungskostenabzugsverbot).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, Decimal
from typing import Any

from foliosimlab.core.events import (
    SOURCE_REAL,
    Buy,
    CashMerger,
    Delisting,
    Deposit,
    DividendPaid,
    Fee,
    InterestPaid,
    LedgerEvent,
    PositionCorrection,
    Reversal,
    Sell,
    SpinOff,
    Split,
    StockMerger,
    TaxPaid,
    TaxRefund,
    TransferIn,
    Vorabpauschale,
    Withdrawal,
    effective,
)
from foliosimlab.core.money import Money, round_cents

QTY_QUANTUM = Decimal("1e-12")


class LedgerError(ValueError):
    """An event violates a ledger invariant; nothing is applied."""


@dataclass(frozen=True, slots=True)
class Lot:
    lot_id: int  # sequence of the opening Buy
    instrument_id: str
    acquired_at: datetime
    quantity: Decimal
    cost: Decimal  # total cost basis, cent-exact
    currency: str


@dataclass(frozen=True, slots=True)
class RealisedLot:
    """The part of one lot consumed by one Sell."""

    sell_sequence: int
    lot_id: int
    instrument_id: str
    sold_at: datetime
    quantity: Decimal
    cost: Decimal
    proceeds: Decimal
    currency: str

    @property
    def pnl(self) -> Decimal:
        return self.proceeds - self.cost


def _entitled(lot: Lot, acquired_before: date | None) -> bool:
    return acquired_before is None or lot.acquired_at.date() < acquired_before


@dataclass(slots=True)
class LedgerState:
    portfolio_id: str
    allow_negative_cash: bool = False
    last_sequence: int = 0
    last_event_time: datetime | None = None
    cash: dict[str, Decimal] = field(default_factory=dict)
    lots: list[Lot] = field(default_factory=list)  # FIFO order (by lot_id)
    realised: list[RealisedLot] = field(default_factory=list)
    # (sequence, instrument_id, is_buy) of the order a following Fee belongs to; derived
    open_order: tuple[int, str, bool] | None = None
    fee_attributed: bool = False  # whether the last applied event was a Fee booked into the basis

    @classmethod
    def replay(
        cls, portfolio_id: str, events: Iterable[LedgerEvent], allow_negative_cash: bool = False
    ) -> "LedgerState":
        state = cls(portfolio_id, allow_negative_cash)
        booked = list(events)
        for e in effective(booked):  # cancelled events out, back-dated bookings in their day
            state.apply(e)
        state.last_sequence = max([state.last_sequence, *(e.sequence for e in booked)])
        return state

    def position(self, instrument_id: str) -> Decimal:
        return sum((x.quantity for x in self.lots if x.instrument_id == instrument_id), Decimal(0))

    def positions(self) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for x in self.lots:
            out[x.instrument_id] = out.get(x.instrument_id, Decimal(0)) + x.quantity
        return out

    def realised_pnl(self) -> dict[str, Decimal]:
        """Realised P/L per currency."""
        out: dict[str, Decimal] = {}
        for r in self.realised:
            out[r.currency] = out.get(r.currency, Decimal(0)) + r.pnl
        return out

    def to_dict(self) -> dict[str, Any]:
        """Canonical text form; equal dicts mean bit-exact equal states."""
        return {
            "portfolio_id": self.portfolio_id,
            "last_sequence": self.last_sequence,
            "cash": {k: str(round_cents(v)) for k, v in sorted(self.cash.items())},
            "lots": [
                [x.lot_id, x.instrument_id, x.acquired_at.isoformat(), str(x.quantity),
                 str(x.cost), x.currency]
                for x in self.lots
            ],
            "realised": [
                [r.sell_sequence, r.lot_id, r.instrument_id, r.sold_at.isoformat(),
                 str(r.quantity), str(r.cost), str(r.proceeds), r.currency]
                for r in self.realised
            ],
        }  # fmt: skip

    # -- apply -----------------------------------------------------------
    def apply(self, e: LedgerEvent) -> None:
        """Validate and apply one event atomically (state unchanged on error)."""
        if e.portfolio_id != self.portfolio_id:
            raise LedgerError("event belongs to another portfolio")
        if e.event_time.tzinfo is None:
            raise LedgerError("event_time must be timezone-aware")
        # Sequences may have gaps (cancelled events) and a booking on a past day comes later
        # in sequence than events after its day: only a missing sequence is an error.
        if e.sequence <= 0:
            raise LedgerError("event has no sequence")
        if self.last_event_time is not None and e.event_time < self.last_event_time:
            raise LedgerError("event_time must not go backwards")

        attributed = False
        cash = dict(self.cash)
        lots = list(self.lots)
        realised = list(self.realised)

        def credit(m: Money) -> None:
            if not m.is_cent_exact():
                raise LedgerError(f"amount not cent-exact: {m.amount}")
            cash[m.currency] = cash.get(m.currency, Decimal(0)) + m.amount

        def positive(m: Money) -> None:
            if m.amount <= 0:
                raise LedgerError("amount must be positive")

        match e:
            case Deposit(amount=a) | TaxRefund(amount=a) | InterestPaid(amount=a):
                positive(a)
                credit(a)
            case Fee(amount=a):
                positive(a)
                credit(Money(-a.amount, a.currency))
                attributed = self._book_fee(e, lots, realised)
            case TaxPaid(amount=a) if e.source == SOURCE_REAL and a.amount == 0:
                pass  # the broker withheld nothing: an entered 0 replaces the estimate
            case Withdrawal(amount=a) | TaxPaid(amount=a):
                positive(a)
                credit(Money(-a.amount, a.currency))
            case PositionCorrection():
                lots = self._correct(e, lots)
            case Reversal():  # replays leave the cancelled event out; nothing to apply
                pass
            case Vorabpauschale(amount=a):  # a tax record: no money, no shares
                if a.amount < 0:
                    raise LedgerError("amount must not be negative")
            case DividendPaid(gross=g, withholding=w, net=n):
                if not (g.currency == w.currency == n.currency):
                    raise LedgerError("dividend currencies differ")
                if g.amount < 0 or w.amount < 0 or g.amount - w.amount != n.amount:
                    raise LedgerError("dividend must satisfy gross - withholding == net >= 0")
                credit(n)
            case TransferIn():
                lots.append(self._transfer_in(e))
                lots.sort(key=lambda x: x.lot_id)
            case Buy():
                self._check_trade(e.quantity, e.price)
                cost = round_cents(e.quantity * e.price)
                credit(Money(-cost, e.currency))
                lots.append(
                    Lot(e.sequence, e.instrument_id, e.event_time, e.quantity, cost, e.currency)
                )
                lots.sort(key=lambda x: x.lot_id)  # spin-off child ids exceed later buy ids
            case Sell():
                self._check_trade(e.quantity, e.price)
                self._sell(
                    e, e.instrument_id, e.quantity, e.price, e.currency, cash, lots, realised
                )
            case Delisting(settlement_price=px) | CashMerger(cash_per_share=px):
                if px < 0:
                    raise LedgerError("price per share must not be negative")
                held = self.position(e.instrument_id)
                if held <= 0:
                    raise LedgerError(f"no position in {e.instrument_id} to close")
                self._sell(e, e.instrument_id, held, px, e.currency, cash, lots, realised)
            case SpinOff():
                lots = self._spin_off(e, lots)
            case StockMerger():
                lots, cash_in = self._stock_merger(e, lots)
                if cash_in > 0:
                    credit(Money(cash_in, e.currency))
            case Split():
                if e.numerator <= 0 or e.denominator <= 0:
                    raise LedgerError("split ratio must be positive")
                lots = [
                    replace(
                        x,
                        quantity=(x.quantity * e.numerator / e.denominator).quantize(
                            QTY_QUANTUM, rounding=ROUND_HALF_EVEN
                        ),
                    )
                    if x.instrument_id == e.instrument_id and _entitled(x, e.acquired_before)
                    else x
                    for x in lots
                ]
            case _:
                raise LedgerError(f"unknown event type {type(e).__name__}")

        if not self.allow_negative_cash and any(v < 0 for v in cash.values()):
            raise LedgerError("cash would become negative")

        self.cash, self.lots, self.realised = cash, lots, realised
        self.fee_attributed = attributed
        if isinstance(e, Buy | Sell | Delisting | CashMerger):
            self.open_order = (e.sequence, e.instrument_id, isinstance(e, Buy))
        elif not isinstance(e, TaxPaid | TaxRefund | Vorabpauschale | Reversal):
            self.open_order = None
        self.last_sequence = max(self.last_sequence, e.sequence)
        self.last_event_time = (
            e.event_time
            if self.last_event_time is None
            else max(self.last_event_time, e.event_time)
        )

    def _book_fee(self, e: Fee, lots: list[Lot], realised: list[RealisedLot]) -> bool:
        """Book an order fee into the basis of ``open_order``; False if it is not attributable."""
        o = self.open_order
        if e.instrument_id is None or o is None or o[1] != e.instrument_id:
            return False
        seq, iid, is_buy = o
        fee = e.amount.amount
        if is_buy:
            for i, x in enumerate(lots):
                if x.lot_id == seq and x.currency == e.amount.currency:
                    lots[i] = replace(x, cost=x.cost + fee)
                    return True
            return False
        idx = [i for i, r in enumerate(realised) if r.sell_sequence == seq]
        if not idx or any(realised[i].currency != e.amount.currency for i in idx):
            return False
        total = sum((realised[i].quantity for i in idx), Decimal(0))
        left = fee
        for n, i in enumerate(idx):
            part = left if n == len(idx) - 1 else round_cents(fee * realised[i].quantity / total)
            left -= part
            realised[i] = replace(realised[i], proceeds=realised[i].proceeds - part)
        return True

    @staticmethod
    def _transfer_in(e: TransferIn) -> Lot:
        """One lot per opening position. An unknown acquisition date counts as 31 December
        of the year before the booking: before the start date, and held all year for the
        Vorabpauschale (§ 18 Abs. 2 InvStG)."""
        if e.quantity <= 0 or e.cost.amount < 0 or e.value.amount < 0:
            raise LedgerError("opening position needs quantity > 0 and non-negative amounts")
        if not (e.cost.is_cent_exact() and e.value.is_cent_exact()):
            raise LedgerError("opening position amounts must be cent-exact")
        day = e.acquired_on or date(e.event_time.year - 1, 12, 31)
        if day > e.event_time.date():
            raise LedgerError("acquisition date must not be after the booking")
        acquired = datetime.combine(day, time(0), tzinfo=UTC)
        return Lot(
            e.sequence, e.instrument_id, acquired, e.quantity, e.cost.amount, e.cost.currency
        )

    @staticmethod
    def _correct(e: PositionCorrection, lots: list[Lot]) -> list[Lot]:
        """Units and cost basis of one instrument set right; no cash, no realised result."""
        if not e.cost.is_cent_exact():
            raise LedgerError("correction amounts must be cent-exact")
        if e.quantity == 0 and e.cost.amount == 0:
            raise LedgerError("correction changes nothing")
        iid, residual = e.instrument_id, e.cost.amount
        if any(x.instrument_id == iid and x.currency != e.cost.currency for x in lots):
            raise LedgerError("correction currency differs from lot currency")
        if e.quantity > 0:
            added = max(residual, Decimal(0))
            residual -= added
            lots = [
                *lots,
                Lot(e.sequence, iid, e.event_time, e.quantity, added, e.cost.currency),
            ]
            lots.sort(key=lambda x: x.lot_id)
        elif e.quantity < 0:
            held = sum((x.quantity for x in lots if x.instrument_id == iid), Decimal(0))
            if -e.quantity > held:
                raise LedgerError(f"cannot correct {e.quantity} of {iid}, held {held}")
            remaining = -e.quantity
            fifo = sorted(
                (i for i, x in enumerate(lots) if x.instrument_id == iid),
                key=lambda i: (lots[i].acquired_at, lots[i].lot_id),
            )
            lots = list(lots)
            for i in fifo:
                if remaining == 0:
                    break
                lot = lots[i]
                take = min(lot.quantity, remaining)
                gone = (
                    lot.cost
                    if take == lot.quantity
                    else round_cents(lot.cost * take / lot.quantity)
                )
                remaining -= take
                residual += gone  # what the lots lose with the units is part of the change
                lots[i] = replace(lot, quantity=lot.quantity - take, cost=lot.cost - gone)
            lots = [x for x in lots if x.quantity > 0]
        if residual != 0:
            idx = [i for i, x in enumerate(lots) if x.instrument_id == iid]
            total = sum((lots[i].quantity for i in idx), Decimal(0))
            if not idx:
                raise LedgerError(f"no position in {iid} to correct the cost of")
            lots = list(lots)
            left = residual
            for n, i in enumerate(idx):
                part = (
                    left if n == len(idx) - 1 else round_cents(residual * lots[i].quantity / total)
                )
                left -= part
                if lots[i].cost + part < 0:
                    raise LedgerError("cost basis would become negative")
                lots[i] = replace(lots[i], cost=lots[i].cost + part)
        return lots

    @staticmethod
    def _check_trade(quantity: Decimal, price: Decimal) -> None:
        if quantity <= 0 or price <= 0:
            raise LedgerError("quantity and price must be positive")

    @staticmethod
    def _spin_off(e: SpinOff, lots: list[Lot]) -> list[Lot]:
        """Cost basis moves proportionally to the child lots (parent keeps the remainder).

        Child lot ids are ``(spin-off sequence << 32) + n`` with ``n`` the child's index (unique,
        also for lots that are themselves spin-off children);
        ``lots`` stays ordered by ``lot_id``, FIFO within an instrument is by acquisition time.
        """
        if e.ratio <= 0 or not Decimal(0) <= e.cost_share <= 1:
            raise LedgerError("spin-off needs ratio > 0 and 0 <= cost_share <= 1")
        if e.child_instrument_id == e.instrument_id:
            raise LedgerError("spin-off child must differ from the parent")
        out: list[Lot] = []
        children: list[Lot] = []
        for x in lots:
            if x.instrument_id != e.instrument_id or not _entitled(x, e.acquired_before):
                out.append(x)
                continue
            child_cost = round_cents(x.cost * e.cost_share)
            out.append(replace(x, cost=x.cost - child_cost))
            qty = (x.quantity * e.ratio).quantize(QTY_QUANTUM, rounding=ROUND_HALF_EVEN)
            if qty > 0:
                children.append(
                    Lot(
                        (e.sequence << 32) + len(children),
                        e.child_instrument_id,
                        x.acquired_at,
                        qty,
                        child_cost,
                        x.currency,
                    )
                )
        if not children:
            raise LedgerError(f"no position in {e.instrument_id} to spin off from")
        return sorted(out + children, key=lambda x: x.lot_id)

    @staticmethod
    def _stock_merger(e: StockMerger, lots: list[Lot]) -> tuple[list[Lot], Decimal]:
        """Replace the old lots by new ones (same cost, date and FIFO order); return cash due.

        Whole new shares only: the fractional entitlement of the total position is removed
        from the newest lots (FIFO sells the oldest first) and paid out at ``fraction_price``.
        Cost basis stays on the remaining shares (§ 20 Abs. 4a Satz 1 EStG); the cash is not
        netted against it (§ 20 Abs. 4a Satz 2 EStG treats it as income).
        """
        if e.ratio <= 0 or e.cash_per_share < 0 or (e.fraction_price or Decimal(0)) < 0:
            raise LedgerError("stock merger needs ratio > 0 and non-negative cash amounts")
        if e.new_instrument_id == e.instrument_id:
            raise LedgerError("merger target must differ from the old instrument")
        old = sorted(
            (x for x in lots if x.instrument_id == e.instrument_id),
            key=lambda x: (x.acquired_at, x.lot_id),
        )
        if not old:
            raise LedgerError(f"no position in {e.instrument_id} to exchange")
        if any(x.currency != e.currency for x in old):
            raise LedgerError("merger currency differs from lot currency")
        held = sum((x.quantity for x in old), Decimal(0))
        entitlement = held * e.ratio
        fraction = entitlement - entitlement.to_integral_value(rounding=ROUND_FLOOR)
        if fraction > 0 and e.fraction_price is None:
            raise LedgerError("fractional entitlement needs a fraction price")
        qtys = [(x.quantity * e.ratio).quantize(QTY_QUANTUM, rounding=ROUND_HALF_EVEN) for x in old]
        left = fraction
        for i in reversed(range(len(qtys))):
            cut = min(qtys[i], left)
            qtys[i] -= cut
            left -= cut
        new: list[Lot] = []
        carry = Decimal(0)  # cost of lots that vanished in the fraction settlement
        for n, (x, q) in enumerate(zip(old, qtys, strict=True)):
            if q > 0:
                new.append(
                    Lot((e.sequence << 32) + n, e.new_instrument_id, x.acquired_at, q,
                        x.cost + carry, x.currency)
                )  # fmt: skip
                carry = Decimal(0)
            else:
                carry += x.cost
        if not new:
            raise LedgerError("exchange leaves no whole share")
        if carry:  # trailing lots cut away: their cost moves to the newest remaining lot
            new[-1] = replace(new[-1], cost=new[-1].cost + carry)
        cash = held * e.cash_per_share + fraction * (e.fraction_price or Decimal(0))
        rest = [x for x in lots if x.instrument_id != e.instrument_id]
        return sorted(rest + new, key=lambda x: x.lot_id), round_cents(cash)

    @staticmethod
    def _sell(
        e: LedgerEvent,
        instrument_id: str,
        quantity: Decimal,
        price: Decimal,
        currency: str,
        cash: dict[str, Decimal],
        lots: list[Lot],
        realised: list[RealisedLot],
    ) -> None:
        held = sum((x.quantity for x in lots if x.instrument_id == instrument_id), Decimal(0))
        if quantity > held:
            raise LedgerError(f"cannot sell {quantity} of {instrument_id}, held {held}")
        total = round_cents(quantity * price)
        remaining, allocated = quantity, Decimal(0)
        fifo = sorted(
            (i for i, x in enumerate(lots) if x.instrument_id == instrument_id),
            key=lambda i: (lots[i].acquired_at, lots[i].lot_id),
        )
        for i in fifo:
            lot = lots[i]
            if remaining == 0:
                break
            if lot.currency != currency:
                raise LedgerError("sell currency differs from lot currency")
            take = min(lot.quantity, remaining)
            last = take == remaining
            cost = lot.cost if take == lot.quantity else round_cents(lot.cost * take / lot.quantity)
            proceeds = total - allocated if last else round_cents(total * take / quantity)
            allocated += proceeds
            remaining -= take
            realised.append(
                RealisedLot(e.sequence, lot.lot_id, lot.instrument_id, e.event_time, take,
                            cost, proceeds, currency)
            )  # fmt: skip
            lots[i] = replace(lot, quantity=lot.quantity - take, cost=lot.cost - cost)
        lots[:] = [x for x in lots if x.quantity > 0]
        cash[currency] = cash.get(currency, Decimal(0)) + total
