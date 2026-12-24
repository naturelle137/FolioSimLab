"""Savings-plan instalments of a real depot: expected until the broker's execution is known (#381).

On a real depot the simulation does not buy at a simulated close. Each due instalment becomes an
*expectation* (``status = expected``): amount and instrument of the plan, nothing in the ledger, so
holdings and cash do not change. The user then

* confirms it with the broker's price, quantity and fee (:meth:`confirm`): a real savings-plan
  purchase of the day the instalment fell due, funded by a real deposit of what the broker took
  (quantity x price + fee), or
* marks it failed (:meth:`fail`): closed without a booking.

Cancelling the real purchase (a reversal) puts the instalment back to ``expected``. A depot with
``auto_confirm_savings`` (and every simulation) keeps the old behaviour and has no expectations.
Open expectations older than :data:`OVERDUE_DAYS` trading days are a data warning of the daily
message.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection, Engine, text

if TYPE_CHECKING:  # real_booking imports the simulator, which imports this module
    from foliosimlab.app.real_booking import RealBookings

OVERDUE_DAYS = 5  # open this many trading days after the plan day: warning in the daily message
EXPECTED, CONFIRMED, FAILED = "expected", "confirmed", "failed"


@dataclass(frozen=True, slots=True)
class Expectation:
    key: str
    plan_id: str
    instrument_id: str
    due: date
    amount: Decimal
    status: str
    booking_sequence: int | None = None
    resolved_at: str | None = None
    unverified: bool = False  # confirmed at the expected value, without the broker's statement


def insert(c: Connection, portfolio_id: str, rows: list[Expectation]) -> None:
    for r in rows:
        c.execute(
            text("INSERT INTO savings_expectation (portfolio_id, key, plan_id, instrument_id, due, "
                 "amount, status) VALUES (:p,:k,:plan,:i,:d,:a,'expected')"),
            {"p": portfolio_id, "k": r.key, "plan": r.plan_id, "i": r.instrument_id,
             "d": r.due.isoformat(), "a": str(r.amount)},
        )  # fmt: skip


def keys(engine: Engine, portfolio_id: str) -> set[str]:
    """Instalments already expected (any status): the simulation does not expect them again."""
    with engine.connect() as c:
        return {
            r[0]
            for r in c.execute(
                text("SELECT key FROM savings_expectation WHERE portfolio_id=:p"),
                {"p": portfolio_id},
            )
        }


def _row(r: Any) -> Expectation:
    k, plan, iid, due, amount, status, seq, at, unverified = r
    return Expectation(
        k, plan, iid, date.fromisoformat(due), Decimal(amount), status, seq, at, bool(unverified)
    )


def listing(engine: Engine, portfolio_id: str, status: str | None = None) -> list[Expectation]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT key, plan_id, instrument_id, due, amount, status, booking_sequence, "
                 "resolved_at, unverified FROM savings_expectation WHERE portfolio_id=:p "
                 "AND (:s IS NULL OR status=:s) ORDER BY due, key"),
            {"p": portfolio_id, "s": status},
        )  # fmt: skip
        return [_row(r) for r in rows]


def get(engine: Engine, portfolio_id: str, key: str) -> Expectation:
    from foliosimlab.app.real_booking import RealBookingError

    found = next((e for e in listing(engine, portfolio_id) if e.key == key), None)
    if found is None:
        raise RealBookingError("real.expectation_unknown")
    return found


def _resolve(
    engine: Engine, portfolio_id: str, key: str, status: str, sequence: int | None,
    unverified: bool = False,
) -> None:  # fmt: skip
    with engine.begin() as c:
        c.execute(
            text("UPDATE savings_expectation SET status=:s, booking_sequence=:q, resolved_at=:t, "
                 "unverified=:u WHERE portfolio_id=:p AND key=:k"),
            {"s": status, "q": sequence, "t": datetime.now(UTC).isoformat(),
             "u": int(unverified), "p": portfolio_id, "k": key},
        )  # fmt: skip


def confirm(
    service: RealBookings, pid: str, key: str, price: Decimal, quantity: Decimal,
    fee: Decimal = Decimal(0), day: date | None = None, unverified: bool = False,
) -> list[int]:  # fmt: skip
    """Book the broker's execution of an open expectation; returns the real events' sequences.

    ``day`` defaults to the plan day. The deposit is what the broker took: it is booked first, so
    the purchase is covered, and goes with the purchase when that is cancelled.
    """
    from foliosimlab.app.real_booking import RealBooking, RealBookingError

    exp = get(service.engine, pid, key)
    if exp.status != EXPECTED:
        raise RealBookingError("real.expectation_closed")
    booking = RealBooking(
        kind="savings_plan", day=day or exp.due, instrument_id=exp.instrument_id,
        quantity=quantity, price=price, fee=fee,
    )  # fmt: skip
    done = service.record(pid, booking, fund=True)
    # The purchase is the first event after the funding deposit.
    _resolve(service.engine, pid, key, CONFIRMED, done.sequences[1], unverified)
    return done.sequences


def fail(engine: Engine, pid: str, key: str) -> None:
    from foliosimlab.app.real_booking import RealBookingError

    if get(engine, pid, key).status != EXPECTED:
        raise RealBookingError("real.expectation_closed")
    _resolve(engine, pid, key, FAILED, None)


def reopen_for(engine: Engine, pid: str, sequence: int) -> None:
    """The real purchase of ``sequence`` was cancelled: its instalment is expected again."""
    with engine.begin() as c:
        c.execute(
            text("UPDATE savings_expectation SET status='expected', booking_sequence=NULL, "
                 "resolved_at=NULL, unverified=0 WHERE portfolio_id=:p AND booking_sequence=:q"),
            {"p": pid, "q": sequence},
        )  # fmt: skip


def overdue(
    engine: Engine, pid: str, today: date, trading_days: int = OVERDUE_DAYS
) -> list[Expectation]:
    """Open expectations whose plan day lies more than ``trading_days`` weekdays before today."""
    from foliosimlab.app.notifications import trading_days_between

    return [
        e for e in listing(engine, pid, EXPECTED)
        if trading_days_between(e.due, today) > trading_days
    ]  # fmt: skip
