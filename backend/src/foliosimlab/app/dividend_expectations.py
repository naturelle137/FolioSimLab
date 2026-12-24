"""Dividends of a real depot: expected until the broker's credit is confirmed (#401).

The simulation does not book an estimated dividend on a real depot and never reinvests one. A due
dividend becomes an *expectation* (``status = expected``) with the estimated gross amount, foreign
withholding tax and German tax; holdings, cash and lots do not change. The user then confirms it
(the real-booking form with the broker's figures, or in bulk at the estimate) or marks it failed.
Cancelling the real dividend puts it back to ``expected``.

Depots that booked estimated dividends before (:func:`reverse_estimates`) get them cancelled by
``Reversal`` events, together with what the dividend mode did with them, and see them as
expected instead.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection, Engine, text

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.core.events import (
    SOURCE_SIM,
    DividendPaid,
    LedgerEvent,
    TaxPaid,
    TaxRefund,
)

if TYPE_CHECKING:  # real_booking imports the simulator, which imports this module
    from foliosimlab.sim.engine import Simulator

EXPECTED, CONFIRMED, FAILED = "expected", "confirmed", "failed"
# A dividend is credited some weeks after its ex-date: warn only after this many trading days.
OVERDUE_DAYS = 30
# ``Reversal.reason`` of an estimated dividend (and its consequences) taken out of a real depot.
REVERSAL_REASON = "dividend_now_expected"

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DividendExpectation:
    key: str
    instrument_id: str
    due: date
    gross: Decimal
    withholding: Decimal
    kapest: Decimal
    soli: Decimal
    kist: Decimal
    status: str = EXPECTED
    booking_sequence: int | None = None
    unverified: bool = False
    in_vorab: bool = False

    @property
    def net(self) -> Decimal:
        """What should arrive: gross less foreign withholding and German tax (estimate)."""
        return self.gross - self.withholding - self.kapest - self.soli - self.kist


def insert(c: Connection, portfolio_id: str, rows: list[DividendExpectation]) -> None:
    for r in rows:
        c.execute(
            text("INSERT OR IGNORE INTO dividend_expectation (portfolio_id, key, instrument_id, "
                 "due, gross, withholding, kapest, soli, kist, status, in_vorab) VALUES "
                 "(:p,:k,:i,:d,:g,:w,:ka,:so,:ki,'expected',:v)"),
            {"p": portfolio_id, "k": r.key, "i": r.instrument_id, "d": r.due.isoformat(),
             "g": str(r.gross), "w": str(r.withholding), "ka": str(r.kapest),
             "so": str(r.soli), "ki": str(r.kist), "v": int(r.in_vorab)},
        )  # fmt: skip


def listing(
    engine: Engine, portfolio_id: str, status: str | None = None
) -> list[DividendExpectation]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT key, instrument_id, due, gross, withholding, kapest, soli, kist, status, "
                 "booking_sequence, unverified, in_vorab FROM dividend_expectation "
                 "WHERE portfolio_id=:p AND (:s IS NULL OR status=:s) ORDER BY due, key"),
            {"p": portfolio_id, "s": status},
        ).all()  # fmt: skip
    return [
        DividendExpectation(
            r[0], r[1], date.fromisoformat(r[2]), Decimal(r[3]), Decimal(r[4]), Decimal(r[5]),
            Decimal(r[6]), Decimal(r[7]), r[8], r[9], bool(r[10]), bool(r[11]),
        )
        for r in rows
    ]  # fmt: skip


def get(engine: Engine, portfolio_id: str, key: str) -> DividendExpectation | None:
    return next((e for e in listing(engine, portfolio_id) if e.key == key), None)


def matching(
    engine: Engine, portfolio_id: str, instrument_id: str, day: date, window: timedelta
) -> DividendExpectation | None:
    """The open expectation a real dividend of ``day`` pays out: the latest one up to ``day``."""
    found = [
        e for e in listing(engine, portfolio_id, EXPECTED)
        if e.instrument_id == instrument_id and day - window <= e.due <= day
    ]  # fmt: skip
    return found[-1] if found else None


def resolve(
    engine: Engine, portfolio_id: str, key: str, status: str, sequence: int | None,
    unverified: bool = False,
) -> None:  # fmt: skip
    with engine.begin() as c:
        c.execute(
            text("UPDATE dividend_expectation SET status=:s, booking_sequence=:q, "
                 "resolved_at=:t, unverified=:u WHERE portfolio_id=:p AND key=:k"),
            {"s": status, "q": sequence, "t": datetime.now(UTC).isoformat(),
             "u": int(unverified), "p": portfolio_id, "k": key},
        )  # fmt: skip


def reopen_for(engine: Engine, portfolio_id: str, sequence: int, settled_before: date) -> list[str]:
    """The real dividend of ``sequence`` was cancelled: it is expected again; returns its keys.

    A fund distribution due before ``settled_before`` is in ``in_vorab``: at that year turn it was
    either still expected or booked into its year, so that Vorabpauschale deducted it
    (§ 18 Abs. 1 Satz 2 InvStG).
    """
    q = {"p": portfolio_id, "q": sequence, "s": settled_before.isoformat()}
    where = " WHERE portfolio_id=:p AND booking_sequence=:q"
    with engine.begin() as c:
        keys = [r[0] for r in c.execute(text("SELECT key FROM dividend_expectation" + where), q)]
        c.execute(
            text("UPDATE dividend_expectation SET status='expected', booking_sequence=NULL, "
                 "resolved_at=NULL, unverified=0, in_vorab=(in_vorab OR due < :s)" + where), q,
        )  # fmt: skip
    return keys


def resize(
    engine: Engine, portfolio_id: str, key: str, gross: Decimal, withholding: Decimal,
    tax: dict[str, Decimal],
) -> None:  # fmt: skip
    """New estimate of an open expectation after the units held before its ex-date changed."""
    with engine.begin() as c:
        c.execute(
            text("UPDATE dividend_expectation SET gross=:g, withholding=:w, kapest=:ka, "
                 "soli=:so, kist=:ki WHERE portfolio_id=:p AND key=:k AND status='expected'"),
            {"g": str(gross), "w": str(withholding), "ka": str(tax["kapest"]),
             "so": str(tax["soli"]), "ki": str(tax["kist"]), "p": portfolio_id, "k": key},
        )  # fmt: skip


def counted_in_vorab(engine: Engine, portfolio_id: str, keys: list[str]) -> None:
    with engine.begin() as c:
        for k in keys:
            c.execute(
                text("UPDATE dividend_expectation SET in_vorab=1 "
                     "WHERE portfolio_id=:p AND key=:k"),
                {"p": portfolio_id, "k": k},
            )  # fmt: skip


def overdue(
    engine: Engine, portfolio_id: str, today: date, trading_days: int = OVERDUE_DAYS
) -> list[DividendExpectation]:
    from foliosimlab.app.notifications import trading_days_between

    return [
        e for e in listing(engine, portfolio_id, EXPECTED)
        if trading_days_between(e.due, today) > trading_days
    ]  # fmt: skip


def _from_event(
    pid: str, e: DividendPaid, events: list[LedgerEvent], last: date
) -> DividendExpectation:
    tax = dict.fromkeys(("kapest", "soli", "kist"), Decimal("0.00"))
    cause = f"{pid}:{e.sequence}"
    for x in events:
        if isinstance(x, TaxPaid | TaxRefund) and x.causation_id == cause and x.kind in tax:
            tax[x.kind] += x.amount.amount if isinstance(x, TaxPaid) else -x.amount.amount
    return DividendExpectation(
        e.data_ref or f"event:{e.sequence}", e.instrument_id, e.event_time.date(),
        e.gross.amount, e.withholding.amount, tax["kapest"], tax["soli"], tax["kist"],
        # The simulation settled that year's Vorabpauschale with this distribution (without one,
        # e.g. Basiszins <= 0, there is nothing left to deduct it from).
        in_vorab=e.event_time.year < last.year,
    )  # fmt: skip


def reverse_estimates(sim: Simulator, portfolio_id: str) -> int:
    """Cancel the estimated dividends a real depot booked before #401, with what the dividend
    mode did with them, and expect them instead. Idempotent; returns how many were reversed.

    A dividend whose reversal the ledger cannot replay (its reinvested units were sold since)
    stays booked and is recorded as such (``reversal_blocked``), never approximated.
    """
    from foliosimlab.app.real_booking import RealBookingError, RealBookings

    engine = sim.db
    if admin.kind_of(engine, portfolio_id) != "real" or admin.is_shadow(engine, portfolio_id):
        return 0

    def estimates() -> list[DividendPaid]:
        return [
            e for e in sim.ledger.events(portfolio_id)
            if isinstance(e, DividendPaid) and e.source == SOURCE_SIM
        ]  # fmt: skip

    found = estimates()
    if not found:
        return 0
    service = RealBookings(sim, sim.store)
    last = sim.last_day(portfolio_id)
    assert last is not None  # there are booked dividends
    expectation = partial(_from_event, last=last)
    try:
        service.expect_dividends(portfolio_id, found, expectation)
        done = len(found)
    except RealBookingError:
        done = 0
        for e in reversed(found):  # one by one, newest first: keep only the blocked ones
            current = {x.sequence: x for x in estimates()}
            if e.sequence not in current:
                continue
            try:
                service.expect_dividends(portfolio_id, [current[e.sequence]], expectation)
                done += 1
            except RealBookingError:
                log.warning("estimated dividend %s of %s cannot be reversed", e.sequence,
                            portfolio_id)  # fmt: skip
                service.note_blocked_reversal(portfolio_id, current[e.sequence])
    if done:  # the alternatives follow: dividends stay cash there as well
        for sid in admin.shadow_ids_of(engine, portfolio_id):
            admin.reset_run(engine, sid)
    return done


def reverse_all(sim: Simulator) -> None:
    """:func:`reverse_estimates` for every real depot (server start); a failure is logged."""
    with sim.db.connect() as c:
        ids = [r[0] for r in c.execute(text("SELECT portfolio_id FROM sim_portfolio"))]
    for pid in ids:
        try:
            reverse_estimates(sim, pid)
        except Exception:
            log.exception("estimated dividends of %s could not be reversed", pid)


def as_dict(e: DividendExpectation) -> dict[str, Any]:
    return {
        "key": e.key, "instrument_id": e.instrument_id, "due": e.due, "gross": str(e.gross),
        "withholding": str(e.withholding), "kapest": str(e.kapest), "soli": str(e.soli),
        "kist": str(e.kist), "net": str(e.net),
    }  # fmt: skip
