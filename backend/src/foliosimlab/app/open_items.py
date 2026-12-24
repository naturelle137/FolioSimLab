"""Open savings-plan executions and dividends of a real depot, resolved in one step (#401).

Bulk confirmation books each item at its **expected value**, without the broker's statement, and
marks it so ("bestätigt ohne Abrechnung"): a savings-plan instalment at the close of its plan day
(the next close within ``MAX_STALENESS_DAYS`` if the exchange was shut, as the simulation buys)
with the fee of the depot's fee profile, a dividend at its estimated gross and withholding (the
German tax stays the engine's estimate). An item without a close stays open: no price is invented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Literal

from foliosimlab.app import dividend_expectations as dividends
from foliosimlab.app import savings_expectations as savings
from foliosimlab.app.real_booking import RealBooking, RealBookingError, RealBookings
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.data.store import AsOfStatus
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, QTY

Action = Literal["confirm", "fail"]


@dataclass(frozen=True, slots=True)
class Failure:
    kind: Literal["savings", "dividend"]
    key: str
    error: str  # a ``real.*`` message key


@dataclass(slots=True)
class Outcome:
    done: int = 0
    failed: list[Failure] = field(default_factory=list)


def plan_day_close(service: RealBookings, instrument_id: str, due: date) -> tuple[date, Decimal]:
    for offset in range(MAX_STALENESS_DAYS + 1):
        day = due + timedelta(days=offset)
        r = service.store.price_as_of(instrument_id, day, 0)
        if r.status is AsOfStatus.OK and r.close is not None:
            return day, r.close
    raise RealBookingError(f"real.price_missing:{instrument_id}")


def confirm_savings(service: RealBookings, pid: str, key: str) -> None:
    exp = savings.get(service.engine, pid, key)
    if exp.status != savings.EXPECTED:
        raise RealBookingError("real.expectation_closed")
    day, price = plan_day_close(service, exp.instrument_id, exp.due)
    inst = service.ledger.get_instrument(exp.instrument_id)
    fee = (
        service.sim.config(pid)
        .fees()
        .fee(exp.amount, savings_plan=True, stock=inst.type is InstrumentType.STOCK, reinvest=False)
    )
    quantity = ((exp.amount - fee) / price).quantize(QTY, rounding=ROUND_DOWN)
    savings.confirm(service, pid, key, price, quantity, fee, day, unverified=True)


def confirm_dividend(service: RealBookings, pid: str, key: str) -> None:
    exp = dividends.get(service.engine, pid, key)
    if exp is None:
        raise RealBookingError("real.expectation_unknown")
    if exp.status != dividends.EXPECTED:
        raise RealBookingError("real.expectation_closed")
    booking = RealBooking(
        kind="dividend", day=exp.due, instrument_id=exp.instrument_id, gross=exp.gross,
        withholding=exp.withholding,
    )  # fmt: skip
    service.record(pid, booking, expectation_key=key, unverified=True)


def fail_dividend(service: RealBookings, pid: str, key: str) -> None:
    exp = dividends.get(service.engine, pid, key)
    if exp is None:
        raise RealBookingError("real.expectation_unknown")
    if exp.status != dividends.EXPECTED:
        raise RealBookingError("real.expectation_closed")
    dividends.resolve(service.engine, pid, key, dividends.FAILED, None)


def resolve_all(
    service: RealBookings, pid: str, action: Action, savings_keys: list[str],
    dividend_keys: list[str],
) -> Outcome:  # fmt: skip
    """Each item on its own, oldest first: one that cannot be booked stays open and is named."""
    service._check_depot(pid, None)
    due = {("savings", e.key): e.due for e in savings.listing(service.engine, pid)}
    due |= {("dividend", e.key): e.due for e in dividends.listing(service.engine, pid)}
    items = [("savings", k) for k in dict.fromkeys(savings_keys)]
    items += [("dividend", k) for k in dict.fromkeys(dividend_keys)]
    items.sort(key=lambda i: (due.get(i, date.max), i))
    out = Outcome()
    with service.batch(pid):
        _resolve_each(service, pid, action, items, out)
    return out


def _resolve_each(
    service: RealBookings, pid: str, action: Action, items: list[tuple[str, str]], out: Outcome
) -> None:
    for kind, key in items:
        try:
            if kind == "savings":
                if action == "confirm":
                    confirm_savings(service, pid, key)
                else:
                    savings.fail(service.engine, pid, key)
            elif action == "confirm":
                confirm_dividend(service, pid, key)
            else:
                fail_dividend(service, pid, key)
        except RealBookingError as exc:
            out.failed.append(Failure(kind, key, str(exc)))  # type: ignore[arg-type]
        else:
            out.done += 1
