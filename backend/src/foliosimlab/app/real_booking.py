"""Real bookings: what the broker actually did, recorded on a real depot (#360).

The user enters trades, dividends, taxes and fees from the broker's statements. They are ledger
events with ``source = real``; nothing is sent to a broker and no order is placed. Everything
else on the depot stays what the simulation estimated and is shown as such.

* A booking is dated by the user's day, which may lie in the past (up to the last simulated day).
  A replay puts it in its day; lots, cash, tax pots, holdings and the stored valuation of that
  day and every later one follow (:func:`restate`).
* A correction is a ``Reversal`` plus the booking entered again; both stay in the journal.
* An estimate the real booking stands for is reversed with it: the estimated dividend of the same
  instrument (its ``data_ref`` moves to the real one, so the simulation does not book it again),
  the simulated purchase or sale of the same day and instrument.
* The broker's tax (KapESt, Soli, KiSt) replaces the engine's estimate for that event, kind by kind;
  every other tax stays an estimate. The taxes of the depot are settled again after each booking
  (``_resettle``): the engine's cumulative liability moves with the new events, so estimated taxes
  after the booking day are corrected, real ones never.
* A real deposit or withdrawal (also its reversal) reaches the depot's shadow alternatives as the
  same cashflow on the same day (``shadows.sync_cashflows``, #392); trades, dividends, fees and
  taxes never do.
* A cancellation can leave too little cash for an estimated tax that stays booked: the missing
  amount is booked as paid in (``_cover_taxes``).
* Cases the replay cannot reproduce raise :class:`RealBookingError` (a message key), never an
  approximation: a fund purchase or distribution in a year whose Vorabpauschale is booked
  (§ 18 InvStG), amounts in a currency other than the depot's, a sale of units not held, cash that
  would become negative.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from itertools import groupby
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import Connection, text

from foliosimlab.app import dividend_expectations as dividends
from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import shadows
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import (
    SOURCE_REAL,
    SOURCE_SIM,
    TAX_BOOKINGS,
    Buy,
    Deposit,
    DividendPaid,
    Fee,
    LedgerEvent,
    PositionCorrection,
    Reversal,
    Sell,
    TaxPaid,
    TaxRefund,
    Vorabpauschale,
    Withdrawal,
    parse_ref,
)
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.ledger import LedgerError, LedgerState
from foliosimlab.core.money import Money, round_cents
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import DecisionRecord, insert_decisions, list_decisions
from foliosimlab.perf.depot_summary import _value
from foliosimlab.sim.engine import Simulator, booked_fund_prices
from foliosimlab.sim.received import instrument_map
from foliosimlab.sim.versions import list_plan_versions, plan_instruments
from foliosimlab.tax.engine import (
    BROKER_DEBIT_FROM,
    TaxEngine,
    TaxNotModelled,
    vorab_awaits_debit,
    vorab_cause,
)
from foliosimlab.tax.rules import rules_for

Kind = Literal["buy", "sell", "savings_plan", "dividend", "fee", "deposit", "withdrawal"]
KINDS: tuple[str, ...] = ("buy", "sell", "savings_plan", "dividend", "fee", "deposit", "withdrawal")
TAX_KINDS = ("kapest", "soli", "kist")  # kinds of the tax events of the engine
SAVINGS_PLAN_CAUSE = "real:savings_plan"
# Decisions of the advisory proposals (#366, #378, #379), their answers, and the booking record.
PROPOSAL_KINDS = (
    "year_end_proposal", "concentration_proposal", "crisis_proposal", "opportunity_proposal",
)  # fmt: skip
PROPOSAL_RESPONSES = ("year_end_response", "concentration_response", "market_watch_response")
PROPOSAL_BOOKING = "proposal_booking"
OWN = "@own"  # causation of a booking's fee and taxes until its sequence is known
# An estimated dividend stands for a real one paid up to this long after its ex-date.
DIVIDEND_WINDOW = timedelta(days=120)


# Cause of a payment booked by :meth:`RealBookings._cover_taxes`.
TAX_PAID_IN = "tax_shortfall:rebooked:"


class RealBookingError(ValueError):
    """A booking that cannot be recorded; the message is a key for the user (``real.*``)."""


@dataclass(frozen=True, slots=True)
class RealBooking:
    """One entry of the form. Tax fields: ``None`` = not entered (the estimate stays)."""

    kind: Kind
    day: date
    instrument_id: str | None = None
    quantity: Decimal | None = None
    price: Decimal | None = None
    fee: Decimal = Decimal(0)  # order fee of a purchase or sale
    amount: Decimal | None = None  # deposit, withdrawal, fee
    gross: Decimal | None = None  # dividend before any tax
    withholding: Decimal = Decimal(0)  # foreign withholding tax on the dividend
    kapest: Decimal | None = None  # tax the broker withheld on a sale or dividend
    soli: Decimal | None = None
    kist: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Booked:
    sequences: list[int]  # the real events
    reversed: list[int]  # estimates and earlier entries cancelled by this booking
    estimated_taxes: int  # tax events the engine booked for it or corrected after it


def _paid_in_for_tax(e: LedgerEvent) -> bool:
    return isinstance(e, Deposit) and (e.causation_id or "").startswith(TAX_PAID_IN)


def _at(day: date) -> datetime:
    return datetime.combine(day, time(0), tzinfo=UTC)


def _cents(v: Decimal, key: str) -> Decimal:
    if v != round_cents(v):
        raise RealBookingError(f"real.amount_not_cents:{key}")
    return v


def _need(v: object, key: str) -> None:
    if v is None:
        raise RealBookingError(f"real.field_missing:{key}")


def _positive(v: Decimal | None, key: str) -> Decimal:
    _need(v, key)
    assert v is not None
    if v <= 0:
        raise RealBookingError(f"real.must_be_positive:{key}")
    return v


def _money(v: Decimal, currency: str, key: str) -> Money:
    return Money(_cents(v, key), currency)


class RealBookings:
    def __init__(self, sim: Simulator, store: MarketStore) -> None:
        self.sim, self.store = sim, store
        self.engine = sim.db
        self.ledger: LedgerService = sim.ledger
        self._deferred: list[tuple[date, bool]] | None = None  # see :meth:`batch`

    @contextmanager
    def batch(self, pid: str) -> Iterator[None]:
        """Several bookings of one depot: every day is valued again (and the alternatives get
        their cashflows) once at the end, not after each booking."""
        self._deferred = []
        try:
            yield
        finally:
            changed, self._deferred = self._deferred, None
            if changed:
                self._follow(pid, min(d for d, _ in changed), any(c for _, c in changed))

    def _follow(self, pid: str, first: date, cashflow: bool) -> None:
        """What follows a change of the ledger from ``first`` on."""
        self.restate(pid, first)
        if cashflow:  # external money in or out reaches the depot's alternatives, only that (#392)
            shadows.sync_cashflows(self.sim, pid, advance=True)

    # -- entry points ----------------------------------------------------------------
    def record(
        self,
        pid: str,
        b: RealBooking,
        fund: bool = False,
        proposal_id: str | None = None,
        today: date | None = None,
        expectation_key: str | None = None,
        unverified: bool = False,
    ) -> Booked:
        """Record ``b``; also cancels the estimates it replaces. All or nothing.

        ``fund``: a purchase of a savings-plan instalment the simulation did not pay in (#381): a
        real deposit of what the broker took comes first, with the purchase as its cause.

        ``proposal_id``: the accepted proposal (#393) the form was opened from; the booking is
        linked to it by a ``proposal_booking`` decision (the proposal and its answer stay as
        they are). An unknown or not accepted proposal refuses the booking.

        A dividend closes the expected one it pays out (#401): ``expectation_key``, else the latest
        open one of the instrument. ``unverified``: confirmed at the estimate, no statement.
        """
        base_currency, last = self._check_depot(pid, b.day)
        if proposal_id is not None:
            self._check_proposal(pid, proposal_id)
        expected = self._expected_dividend(pid, b, expectation_key)
        current = self.ledger.events(pid)
        after_last = self.ledger.state(pid).last_sequence
        events, gone = self._events(pid, b, base_currency, current, last, expected)
        lead = 0
        if fund:
            order, *rest = events
            assert isinstance(order, Buy)
            paid = round_cents(order.quantity * order.price) + b.fee
            deposit = Deposit(
                portfolio_id=pid, event_time=order.event_time, source=SOURCE_REAL,
                amount=Money(paid, base_currency), causation_id=OWN,
            )  # fmt: skip
            events, lead = [deposit, order, *rest], 1
        done = self._commit(pid, events, gone, current, b.day, after_last, lead=lead)
        if expected is not None:
            dividends.resolve(
                self.engine, pid, expected.key, dividends.CONFIRMED, done.sequences[0], unverified
            )
        if proposal_id is not None:
            self._link_proposal(pid, proposal_id, done.sequences, today or date.today())
        return done

    def _expected_dividend(
        self, pid: str, b: RealBooking, key: str | None
    ) -> dividends.DividendExpectation | None:
        if key is None:
            if b.kind != "dividend" or b.instrument_id is None:
                return None
            return dividends.matching(self.engine, pid, b.instrument_id, b.day, DIVIDEND_WINDOW)
        found = dividends.get(self.engine, pid, key)
        if found is None or b.kind != "dividend" or found.instrument_id != b.instrument_id:
            raise RealBookingError("real.expectation_unknown")
        if found.status != dividends.EXPECTED:
            raise RealBookingError("real.expectation_closed")
        return found

    def expect_dividends(
        self,
        pid: str,
        estimates: list[DividendPaid],
        expectation: Callable[
            [str, DividendPaid, list[LedgerEvent]], dividends.DividendExpectation
        ],
    ) -> None:
        """Reverse estimated dividends with their consequences and store them as expected, in
        one transaction (#401)."""
        current = self.ledger.events(pid)
        gone: list[LedgerEvent] = []
        rows = []
        for e in estimates:
            gone += [e, *self._consequences(pid, current, e)]
            rows.append(expectation(pid, e, current))
        rows = self._for_held_units(pid, current, gone, estimates, rows)
        day = min(e.event_time.date() for e in estimates)
        self._commit(
            pid, [], gone, current, day, self.ledger.state(pid).last_sequence,
            dividends.REVERSAL_REASON, within=lambda c: dividends.insert(c, pid, rows),
        )  # fmt: skip

    def _for_held_units(
        self,
        pid: str,
        current: list[LedgerEvent],
        gone: list[LedgerEvent],
        estimates: list[DividendPaid],
        rows: list[dividends.DividendExpectation],
    ) -> list[dividends.DividendExpectation]:
        """The estimates counted reinvested units the broker never held: each amount is taken
        again from the dividend per share and the units held without them."""
        skip = {e.sequence for e in gone}

        def units(before: DividendPaid, without: set[int]) -> Decimal:
            state = LedgerState(pid, allow_negative_cash=True)
            for x in current:
                if x.sequence == before.sequence:
                    break
                if x.sequence not in without and not isinstance(x, TaxPaid | TaxRefund):
                    state.apply(x)
            return state.position(before.instrument_id)

        out = []
        for e, row in zip(estimates, rows, strict=True):
            held, real = units(e, set()), units(e, skip)
            if held <= 0 or held == real:
                out.append(row)
                continue
            per_share = self._per_share(e.instrument_id, e.event_time.date(), e.data_ref)
            gross = round_cents(real * per_share if per_share else row.gross * real / held)
            withheld = round_cents(row.withholding * gross / row.gross)
            tax = self._tax_of(pid, current, skip, e, gross, withheld)
            out.append(
                replace(
                    row,
                    gross=gross,
                    withholding=withheld,
                    kapest=tax["kapest"],
                    soli=tax["soli"],
                    kist=tax["kist"],
                )
            )
        return out

    def _per_share(self, iid: str, day: date, ref: str | None) -> Decimal | None:
        key = parse_ref(ref)
        return next(
            (
                a.value
                for a in self.store.corporate_actions(iid, day)
                if key is not None and a.ex_date == key[1] and a.kind.value == key[2]
            ),
            None,
        )

    def _resize_expected(
        self, pid: str, before: list[LedgerEvent], after: list[LedgerEvent],
        keys: list[str] | None = None,
    ) -> None:  # fmt: skip
        """A booking changed the units held before an open ex-date (a confirmed instalment, a
        backdated trade): the expected dividend follows, at the dividend per share. ``keys``
        limits this to those expectations."""

        def units(events: list[LedgerEvent], iid: str, due: date) -> Decimal:
            state = LedgerState(pid, allow_negative_cash=True)
            for x in events:
                if x.event_time.date() < due and not isinstance(x, TaxPaid | TaxRefund):
                    state.apply(x)
            return state.position(iid)

        for row in dividends.listing(self.engine, pid, dividends.EXPECTED):
            if keys is not None and row.key not in keys:
                continue
            old = units(before, row.instrument_id, row.due)
            new = units(after, row.instrument_id, row.due)
            if old == new:
                continue
            per_share = self._per_share(row.instrument_id, row.due, row.key)
            if per_share is not None:
                gross = round_cents(row.gross + (new - old) * per_share)
            elif old > 0:
                gross = round_cents(row.gross * new / old)
            else:
                continue
            if gross <= 0:
                continue  # nothing held any more: the user marks it failed
            withheld = round_cents(row.withholding * gross / row.gross)
            currency = self.ledger.get_portfolio(pid).base_currency
            estimate = DividendPaid(
                portfolio_id=pid, event_time=_at(row.due), instrument_id=row.instrument_id,
                gross=Money(gross, currency), withholding=Money(withheld, currency),
                net=Money(gross - withheld, currency), data_ref=row.key,
            )  # fmt: skip
            events = self.ledger.events(pid)
            tax = self._tax_of(pid, events, set(), estimate, gross, withheld)
            dividends.resize(self.engine, pid, row.key, gross, withheld, tax)

    def _tax_of(
        self,
        pid: str,
        current: list[LedgerEvent],
        skip: set[int],
        estimate: DividendPaid,
        gross: Decimal,
        withheld: Decimal,
    ) -> dict[str, Decimal]:
        """The German tax the engine would estimate on ``gross`` paid instead of ``estimate``."""
        cfg = self.sim.config(pid)
        rules_from = self.sim.split_rules_from(pid)
        engine = TaxEngine(
            pid, instrument_map(self.ledger, cfg.instruments, current), cfg.tax_profile(),
            booked_fund_prices(self.engine, self.store, pid, rules_from, self.sim.last_day(pid)),
            rules_from, self.sim.credit_rules_from(pid), current,
        )  # fmt: skip
        for x in current:
            if x.sequence == estimate.sequence or x.event_time > estimate.event_time:
                break
            if x.sequence not in skip and not isinstance(x, TAX_BOOKINGS):
                engine.process(x)
        paid = replace(
            estimate,
            gross=Money(gross, estimate.gross.currency),
            withholding=Money(withheld, estimate.gross.currency),
            net=Money(gross - withheld, estimate.gross.currency),
        )
        tax = dict.fromkeys(TAX_KINDS, Decimal("0.00"))
        for t in engine.process(paid):
            if isinstance(t, TaxPaid | TaxRefund) and t.kind in tax:
                tax[t.kind] += t.amount.amount if isinstance(t, TaxPaid) else -t.amount.amount
        return tax

    def note_blocked_reversal(self, pid: str, e: DividendPaid) -> None:
        """A visible record that an estimated dividend stays booked (once)."""
        ref = e.data_ref or f"event:{e.sequence}"
        day = e.event_time.date()
        existing = list_decisions(self.engine, pid)
        if any(d.reason_key == "reversal_blocked" and d.payload.get("data_ref") == ref
               for d in existing):  # fmt: skip
            return
        with self.engine.begin() as c:
            ordinal = c.execute(
                text("SELECT COALESCE(MAX(ordinal),0)+1 FROM decision "
                     "WHERE portfolio_id=:p AND day=:d"),
                {"p": pid, "d": day.isoformat()},
            ).scalar_one()  # fmt: skip
            insert_decisions(c, [DecisionRecord(
                str(uuid4()), pid, day, int(ordinal), "dividend", "advisory", "rejected",
                "reversal_blocked",
                {"instrument_id": e.instrument_id, "gross": str(e.gross.amount), "data_ref": ref},
            )])  # fmt: skip

    def _check_proposal(self, pid: str, proposal_id: str) -> None:
        decisions = list_decisions(self.engine, pid)
        if not any(d.id == proposal_id and d.kind in PROPOSAL_KINDS for d in decisions):
            raise RealBookingError("real.proposal_unknown")
        if not any(
            d.kind in PROPOSAL_RESPONSES
            and d.outcome == "accepted"
            and d.payload.get("proposal_id") == proposal_id
            for d in decisions
        ):
            raise RealBookingError("real.proposal_not_accepted")

    def _link_proposal(self, pid: str, proposal_id: str, sequences: list[int], day: date) -> None:
        """The decision log's record that the accepted proposal was booked (immutable)."""
        with self.engine.begin() as c:
            ordinal = c.execute(
                text(
                    "SELECT COALESCE(MAX(ordinal),0)+1 FROM decision "
                    "WHERE portfolio_id=:p AND day=:d"
                ),
                {"p": pid, "d": day.isoformat()},
            ).scalar_one()
            insert_decisions(
                c,
                [
                    DecisionRecord(
                        str(uuid4()),
                        pid,
                        day,
                        int(ordinal),
                        PROPOSAL_BOOKING,
                        "advisory",
                        "booked",
                        payload={"proposal_id": proposal_id, "sequences": sequences},
                    )  # fmt: skip
                ],
            )

    def record_vorab(self, pid: str, year: int, amount: Decimal, day: date) -> Booked:
        """Record what the broker debited for the Vorabpauschale of ``year`` (§ 18 Abs. 3
        InvStG: received in ``year + 1``); 0 marks the debit as not taken ("ausgefallen").

        The amount replaces the estimate of that year, also one booked before (with the
        payment into the depot it needed). It is split into KapESt, Soli and church tax in the
        ratio the law sets (§ 4 SolZG, § 32d Abs. 1 EStG). Cash the depot lacks on that day
        is booked as paid in by the investor (§ 44 Abs. 1 Satz 7, Abs. 1b EStG).
        """
        base, _ = self._check_depot(pid, day)
        if amount < 0:
            raise RealBookingError("real.must_not_be_negative:amount")
        _cents(amount, "amount")
        if day.year <= year:
            raise RealBookingError(f"real.vorab_day_early:{year + 1}-01-01")
        current = self.ledger.events(pid)
        cause = vorab_cause(pid, year)
        booked = any(
            isinstance(e, Vorabpauschale) and e.year == year and vorab_awaits_debit(e)
            for e in current
        )
        if year < BROKER_DEBIT_FROM or not booked:
            raise RealBookingError("real.vorab_unknown")
        taxes = [
            e for e in current if isinstance(e, TaxPaid | TaxRefund) and e.causation_id == cause
        ]
        if any(e.source == SOURCE_REAL for e in taxes):
            raise RealBookingError("real.vorab_recorded")
        decisions = {e.decision_id for e in taxes} - {None}
        gone: list[LedgerEvent] = [
            *taxes,
            *(
                e
                for e in current
                if isinstance(e, Deposit) and e.source == SOURCE_SIM and e.decision_id in decisions
            ),
        ]
        rules = rules_for(year + 1)
        church = self.sim.config(pid).tax_profile().church_tax_rate
        kapest = round_cents(amount / (1 + rules.soli_rate + church))
        soli = round_cents(kapest * rules.soli_rate) if church else amount - kapest
        kinds = [("kapest", kapest), ("soli", soli), ("kist", amount - kapest - soli)]
        common: dict[str, Any] = {
            "portfolio_id": pid,
            "event_time": _at(day),
            "source": SOURCE_REAL,
            "causation_id": cause,
        }
        new: list[LedgerEvent] = [
            TaxPaid(amount=Money(v, base), kind=k, **common) for k, v in kinds if v > 0
        ] or [TaxPaid(amount=Money(Decimal("0.00"), base), kind="kapest", **common)]
        short = self._shortfall(pid, current, gone, new, day)
        if short > 0:
            new.insert(0, Deposit(amount=Money(short, base), **common))
        after_last = self.ledger.state(pid).last_sequence
        return self._commit(pid, new, gone, current, day, after_last)

    def _shortfall(
        self, pid: str, current: list[LedgerEvent], gone: list[LedgerEvent],
        new: list[LedgerEvent], day: date,
    ) -> Decimal:  # fmt: skip
        """Cash missing on or after ``day`` once ``new`` is booked."""
        gone_seq = {e.sequence for e in gone}
        top = self.ledger.state(pid).last_sequence
        events = [e for e in current if e.sequence not in gone_seq]
        events += [replace(e, sequence=top + 1 + i) for i, e in enumerate(new)]
        state = LedgerState(pid, allow_negative_cash=True)
        lowest = Decimal(0)
        for e in sorted(events, key=lambda e: (e.event_time, e.sequence)):
            state.apply(e)
            if e.event_time.date() >= day:
                lowest = min(lowest, state.cash.get("EUR", Decimal(0)))
        return -lowest

    def correct(self, pid: str, day: date, corrections: list[PositionCorrection]) -> Booked:
        """Book position corrections of the reconciliation (#380) on ``day``: units and cost
        basis only, no cash, no sale. All or nothing; the taxes are settled again."""
        base_currency, last = self._check_depot(pid, day)
        current = self.ledger.events(pid)
        after_last = self.ledger.state(pid).last_sequence
        new: list[LedgerEvent] = []
        for c in corrections:
            inst = self.ledger.get_instrument(c.instrument_id)
            if inst.currency != base_currency or c.cost.currency != base_currency:
                raise RealBookingError(f"real.currency_not_modelled:{c.instrument_id}")
            if inst.type is InstrumentType.ETF and c.quantity != 0 and day.year < last.year:
                raise RealBookingError(f"real.backdated_fund_closed_year:{c.instrument_id}")
            new.append(replace(c, portfolio_id=pid, event_time=_at(day), source=SOURCE_REAL))
        return self._commit(pid, new, [], current, day, after_last)

    def reverse(self, pid: str, sequence: int, reason: str | None = None) -> Booked:
        """Cancel a real booking (and what belongs to it); enter it again to correct it."""
        self._check_depot(pid, None)
        raw = self.ledger.events(pid, raw=True)
        target = next((e for e in raw if e.sequence == sequence), None)
        if target is None:
            raise RealBookingError("real.event_unknown")
        if target.source != SOURCE_REAL or isinstance(target, Reversal):
            raise RealBookingError("real.not_a_real_booking")
        if any(isinstance(e, Reversal) and e.reverses == sequence for e in raw):
            raise RealBookingError("real.already_reversed")
        current = self.ledger.events(pid)
        cause = f"{pid}:{sequence}"
        gone = [
            target,
            *(e for e in current if e.source == SOURCE_REAL and e.causation_id == cause),
        ]
        if (target.causation_id or "").startswith(f"{pid}:vorabpauschale:"):
            # A recorded debit is one booking: its taxes and the payment that covered them.
            gone = [
                e for e in current
                if e.source == SOURCE_REAL and e.causation_id == target.causation_id
            ]  # fmt: skip
        booked = self._commit(
            pid, [], gone, current, target.event_time.date(),
            self.ledger.state(pid).last_sequence, reason,
        )  # fmt: skip
        from foliosimlab.app.savings_expectations import reopen_for  # import cycle

        reopen_for(self.engine, pid, sequence)  # a confirmed instalment is expected again
        self._reopen_dividend(pid, target, raw)
        return booked

    def _reopen_dividend(self, pid: str, target: LedgerEvent, raw: list[LedgerEvent]) -> None:
        """A cancelled real dividend is expected again, on the units held now: its row was not
        resized while it was booked."""
        if not isinstance(target, DividendPaid):
            return
        fund = self.ledger.get_instrument(target.instrument_id).type is InstrumentType.ETF
        last = self.sim.last_day(pid)
        assert last is not None  # checked by the reversal
        settled = date(last.year, 1, 1) if fund else date.min
        keys = dividends.reopen_for(self.engine, pid, target.sequence, settled)
        booked_at = [e for e in raw if e.sequence < target.sequence]
        reversed_then = {e.reverses for e in booked_at if isinstance(e, Reversal)}
        then = sorted(
            (e for e in booked_at
             if not isinstance(e, Reversal) and e.sequence not in reversed_then),
            key=lambda e: (e.event_time, e.sequence),
        )  # fmt: skip
        self._resize_expected(pid, then, self.ledger.events(pid), keys)

    # -- checks ----------------------------------------------------------------------
    def _check_depot(self, pid: str, day: date | None) -> tuple[str, date]:
        if not admin.exists(self.engine, pid):
            raise RealBookingError("sim.portfolio_unknown")
        if admin.kind_of(self.engine, pid) != "real":
            raise RealBookingError("real.not_a_real_depot")
        last = self.sim.last_day(pid)
        if last is None:
            raise RealBookingError("real.not_simulated_yet")
        portfolio = self.ledger.get_portfolio(pid)
        if day is not None:
            if day < portfolio.start_date:
                raise RealBookingError(f"real.before_start:{portfolio.start_date.isoformat()}")
            if day > last:
                raise RealBookingError(f"real.after_last_day:{last.isoformat()}")
        return portfolio.base_currency, last

    # -- events of a booking -----------------------------------------------------------
    @staticmethod
    def _conforms(b: RealBooking) -> None:
        """Only the fields of the booking's kind may be given: a tax entered on a deposit would
        otherwise be dropped silently."""
        trade = {"instrument_id", "quantity", "price", "fee"}
        allowed = {
            "buy": trade,
            "savings_plan": trade,
            "sell": {*trade, "kapest", "soli", "kist"},
            "dividend": {"instrument_id", "gross", "withholding", "kapest", "soli", "kist"},
            "fee": {"amount"},
            "deposit": {"amount"},
            "withdrawal": {"amount"},
        }[b.kind]
        for name in (
            "instrument_id",
            "quantity",
            "price",
            "amount",
            "gross",
            "kapest",
            "soli",
            "kist",
        ):
            if getattr(b, name) is not None and name not in allowed:
                raise RealBookingError(f"real.field_not_for_kind:{name}")
        for name in ("fee", "withholding"):
            if getattr(b, name) and name not in allowed:
                raise RealBookingError(f"real.field_not_for_kind:{name}")

    def _held_instruments(self, pid: str) -> set[str]:
        """Instruments the simulation prices and values: the configured ones and those of
        savings plans, as received ones follow from the ledger."""
        return {
            *self.sim.config(pid).instruments,
            *plan_instruments(list_plan_versions(self.engine, pid)),
            *instrument_map(self.ledger, [], self.ledger.events(pid)),
        }

    def _events(
        self, pid: str, b: RealBooking, base: str, current: list[LedgerEvent], last: date,
        expected: dividends.DividendExpectation | None = None,
    ) -> tuple[list[LedgerEvent], list[LedgerEvent]]:  # fmt: skip
        """The new real events (the first is the booking itself) and the estimates they replace."""
        self._conforms(b)
        at = _at(b.day)
        common: dict[str, Any] = {"portfolio_id": pid, "event_time": at, "source": SOURCE_REAL}
        gone: list[LedgerEvent] = []
        out: list[LedgerEvent] = []

        if b.kind in ("deposit", "withdrawal", "fee"):
            amount = _money(_positive(b.amount, "amount"), base, "amount")
            cls = {"deposit": Deposit, "withdrawal": Withdrawal, "fee": Fee}[b.kind]
            out.append(cls(amount=amount, **common))
            return out, gone
        iid = b.instrument_id
        _need(iid, "instrument_id")
        assert iid is not None
        if iid not in self._held_instruments(pid):
            raise RealBookingError(f"real.instrument_not_in_depot:{iid}")
        try:
            inst = self.ledger.get_instrument(iid)
        except LedgerError:
            raise RealBookingError(f"real.instrument_unknown:{iid}") from None
        if inst.currency != base:
            raise RealBookingError(f"real.currency_not_modelled:{iid}")
        fund = inst.type is InstrumentType.ETF
        # A distribution already counted in the Vorabpauschale of its ex-date's year may be booked
        # into that year or a later one; no year deducts it a second time.
        counted = expected is not None and expected.in_vorab and b.day.year >= expected.due.year
        if fund and b.kind != "sell" and b.day.year < last.year and not counted:
            # The Vorabpauschale of that year is booked without these units or distributions.
            raise RealBookingError(f"real.backdated_fund_closed_year:{iid}")
        if b.kind == "dividend":
            gross = _money(_positive(b.gross, "gross"), base, "gross")
            held = _money(b.withholding, base, "withholding")
            if held.amount < 0 or held.amount > gross.amount:
                raise RealBookingError("real.withholding_range")
            estimate = self._estimated_dividend(current, iid, b.day)
            late = fund and counted and expected is not None and b.day.year > expected.due.year
            out.append(
                DividendPaid(
                    instrument_id=iid,
                    gross=gross,
                    withholding=held,
                    net=gross - held,
                    vorab_year=expected.due.year if late and expected else None,
                    data_ref=estimate.data_ref
                    if estimate
                    else (expected.key if expected else None),
                    **common,
                )  # fmt: skip
            )
            if estimate is not None:
                gone += [estimate, *self._consequences(pid, current, estimate)]
        else:
            qty = _positive(b.quantity, "quantity")
            price = _positive(b.price, "price")
            order = (Sell if b.kind == "sell" else Buy)(
                instrument_id=iid, quantity=qty, price=price, currency=inst.currency,
                causation_id=SAVINGS_PLAN_CAUSE if b.kind == "savings_plan" else None, **common,
            )  # fmt: skip
            out.append(order)
            estimate_order = self._estimated_order(current, type(order), iid, b.day)
            if estimate_order is not None:
                gone += estimate_order
            if b.fee:
                fee = _money(_positive(b.fee, "fee"), base, "fee")
                out.append(Fee(amount=fee, instrument_id=iid, causation_id=OWN, **common))
        for kind, value in zip(TAX_KINDS, (b.kapest, b.soli, b.kist), strict=True):
            if value is None:
                continue
            amount = Money(round_cents(abs(_cents(value, kind))), base)
            cls = TaxRefund if value < 0 else TaxPaid
            if value == 0:
                cls = TaxPaid  # entered as 0: the broker withheld nothing, no estimate either
            out.append(cls(amount=amount, kind=kind, causation_id=OWN, **common))
        return out, gone

    @staticmethod
    def _estimated_dividend(events: list[LedgerEvent], iid: str, day: date) -> DividendPaid | None:
        """The simulated dividend of ``iid`` the real one pays out: the latest up to ``day``
        (and ``DIVIDEND_WINDOW`` before it) that no real booking stands for yet."""
        found = [
            e for e in events
            if isinstance(e, DividendPaid) and e.source == SOURCE_SIM and e.instrument_id == iid
            and day - DIVIDEND_WINDOW <= e.event_time.date() <= day
        ]  # fmt: skip
        return max(found, key=lambda e: (e.event_time, e.sequence), default=None)

    def _consequences(
        self, pid: str, events: list[LedgerEvent], dividend: DividendPaid
    ) -> list[LedgerEvent]:
        """What the dividend mode of the simulation did with the estimated dividend: the payout
        and the reinvestment (a purchase and its fee). The real dividend arrives as cash; what
        the investor does with it is booked as it happens."""
        day = dividend.event_time.date()
        ids = {dividend.decision_id} - {None}
        ids |= {
            d.id
            for d in list_decisions(self.engine, pid, day)
            if d.kind == "dividend_reinvest"
            and d.payload.get("instrument_id") == dividend.instrument_id
        }
        return [
            e
            for e in events
            if e.source == SOURCE_SIM
            and e.decision_id in ids
            and e is not dividend
            and not isinstance(e, DividendPaid | TaxPaid | TaxRefund)
        ]

    @staticmethod
    def _estimated_order(
        events: list[LedgerEvent], cls: type[LedgerEvent], iid: str, day: date
    ) -> list[LedgerEvent] | None:
        """A simulated purchase / sale of the same day and instrument with its order fee."""
        for i, e in enumerate(events):
            if (type(e) is cls and e.source == SOURCE_SIM and e.event_time.date() == day
                    and getattr(e, "instrument_id", None) == iid):  # fmt: skip
                nxt = events[i + 1] if i + 1 < len(events) else None
                same = (
                    isinstance(nxt, Fee)
                    and nxt.source == SOURCE_SIM
                    and nxt.instrument_id == iid
                    and nxt.event_time == e.event_time
                )
                fee = [nxt] if same and nxt is not None else []
                return [e, *fee]
        return None

    # -- commit ----------------------------------------------------------------------
    def resettle(self, pid: str, since: date) -> None:
        """Settle the estimated taxes from ``since`` again (the tax profile changed, #405)."""
        current = self.ledger.events(pid)
        after_last = self.ledger.state(pid).last_sequence
        self._commit(pid, [], [], current, since, after_last, cover=True)

    def _commit(
        self, pid: str, new: list[LedgerEvent], gone: list[LedgerEvent],
        current: list[LedgerEvent], day: date, last_sequence: int, reason: str | None = None,
        lead: int = 0, within: Callable[[Connection], None] | None = None,
        cover: bool = False,
    ) -> Booked:  # fmt: skip
        """Reverse ``gone``, book ``new``, settle the taxes again, restate the valuations."""
        n = last_sequence
        reversals = [
            Reversal(
                portfolio_id=pid,
                event_time=e.event_time,
                reverses=e.sequence,
                reason=reason,
                source=SOURCE_REAL,
            )  # fmt: skip
            for e in gone
        ]
        # The booking's own event (after ``lead`` funding events): fee and taxes follow it.
        own = f"{pid}:{n + len(reversals) + lead + 1}"
        sequenced = [
            replace(e, sequence=n + len(reversals) + i + 1,
                    causation_id=own if e.causation_id == OWN else e.causation_id)
            for i, e in enumerate(new)
        ]  # fmt: skip
        gone_seq = {e.sequence for e in gone}
        after = [e for e in current if e.sequence not in gone_seq]
        after = sorted([*after, *sequenced], key=lambda e: (e.event_time, e.sequence))
        # The ledger's own checks first (units held, cash), without the estimated taxes: they
        # are settled again below.
        untaxed = [
            e for e in after if not (isinstance(e, TaxPaid | TaxRefund) and e.source == SOURCE_SIM)
        ]
        try:
            LedgerState.replay(pid, untaxed, self.ledger.get_portfolio(pid).allow_negative_cash)
        except LedgerError as exc:
            raise RealBookingError(self._reason(str(exc))) from exc
        # Taxes of a reversed event go with it: they are settled again below.
        tax_gone, tax_new = self._resettle(
            pid, after, min([day, *(e.event_time.date() for e in gone)])
        )
        tax_gone, tax_new = self._cover_taxes(pid, after, tax_gone, tax_new, cover or bool(gone))
        top = n + len(reversals) + len(sequenced)
        tax_reversals = [
            Reversal(portfolio_id=pid, event_time=e.event_time, reverses=e.sequence,
                     source=SOURCE_REAL)
            for e in tax_gone
        ]  # fmt: skip
        events = [
            *reversals,
            *sequenced,
            *tax_reversals,
            *(replace(e, sequence=top + len(tax_reversals) + i + 1) for i, e in enumerate(tax_new)),
        ]

        def unchanged(c: Connection) -> None:
            seen = c.execute(
                text("SELECT max(sequence) FROM ledger_event WHERE portfolio_id=:p"), {"p": pid}
            ).scalar()
            if seen != top + len(tax_reversals) + len(tax_new):
                raise LedgerError("the ledger changed while booking; try again")
            if within is not None:
                within(c)

        try:
            self.ledger.record([replace(e, sequence=0) for e in events], within=unchanged)
        except LedgerError as exc:
            raise RealBookingError(self._reason(str(exc))) from exc
        if within is None:  # reversed estimates are sized by ``_for_held_units``
            self._resize_expected(pid, current, after)
        first = min([day, *(e.event_time.date() for e in events)])
        cashflow = any(isinstance(e, Deposit | Withdrawal) for e in (*new, *gone))
        if self._deferred is None:
            self._follow(pid, first, cashflow)
        else:
            self._deferred.append((first, cashflow))
        return Booked(
            [e.sequence for e in sequenced],
            [e.reverses for e in (*reversals, *tax_reversals)],
            sum(isinstance(e, TaxPaid | TaxRefund) for e in tax_new),
        )

    @staticmethod
    def _reason(message: str) -> str:
        if message.startswith("cash would become negative"):
            return "real.cash_negative"
        if message.startswith("cannot sell"):
            return "real.position_too_small"
        return f"real.invalid:{message}"

    # -- taxes -----------------------------------------------------------------------
    def _resettle(
        self, pid: str, after: list[LedgerEvent], since: date
    ) -> tuple[list[LedgerEvent], list[LedgerEvent]]:
        """Estimated tax events to cancel and book so that the estimates match a replay of
        ``after`` (the engine's cumulative liability), from ``since``. Real taxes stay and
        replace the estimate of their cause and kind."""
        cfg = self.sim.config(pid)
        instruments = instrument_map(self.ledger, cfg.instruments, after)
        rules_from = self.sim.split_rules_from(pid)
        tax = TaxEngine(
            pid, instruments, cfg.tax_profile(),
            booked_fund_prices(self.engine, self.store, pid, rules_from, self.sim.last_day(pid)),
            rules_from, self.sim.credit_rules_from(pid), after,
            broker_debits_vorab=True,
        )  # fmt: skip
        emitted: list[LedgerEvent] = []
        try:
            for e in after:
                if not isinstance(e, TAX_BOOKINGS):
                    emitted += tax.process(e)
            # Also without an event in a later year, its turn has booked the Vorabpauschale
            # tax of the year before (§ 18 Abs. 3 InvStG).
            last = self.sim.last_day(pid)
            assert last is not None  # checked by the booking
            emitted += tax.start_day(last)
        except (TaxNotModelled, ValueError) as exc:
            raise RealBookingError(f"real.not_modelled:{exc}") from exc
        entered = {
            (e.causation_id, e.kind)
            for e in after if isinstance(e, TaxPaid | TaxRefund) and e.source == SOURCE_REAL
        }  # fmt: skip

        def signed(e: LedgerEvent) -> Decimal:
            assert isinstance(e, TaxPaid | TaxRefund)
            return e.amount.amount if isinstance(e, TaxPaid) else -e.amount.amount

        # The tax a real order fee changes is the order's: both are one booking.
        own = {
            f"{pid}:{e.sequence}": e.causation_id
            for e in after
            if isinstance(e, Fee) and e.source == SOURCE_REAL and e.causation_id
        }

        def cause(e: TaxPaid | TaxRefund) -> tuple[str | None, str]:
            return (own.get(e.causation_id or "", e.causation_id), e.kind)

        want: dict[tuple[str | None, str], Decimal] = {}
        # A Vorabpauschale's tax keeps the time the year turn booked it at.
        when: dict[tuple[str | None, str], datetime] = {
            (e.causation_id, kind): e.event_time
            for e in after if isinstance(e, Vorabpauschale) for kind in ("kapest", "soli", "kist")
        }  # fmt: skip
        for e in emitted:
            if isinstance(e, TaxPaid | TaxRefund) and cause(e) not in entered:
                key = cause(e)
                want[key] = want.get(key, Decimal(0)) + signed(e)
                when.setdefault(key, e.event_time)
        have: dict[tuple[str | None, str], list[LedgerEvent]] = {}
        for e in after:
            if isinstance(e, TaxPaid | TaxRefund) and e.source == SOURCE_SIM:
                have.setdefault((e.causation_id, e.kind), []).append(e)
        gone: list[LedgerEvent] = []
        new: list[TaxPaid | TaxRefund] = []
        for key in sorted(want.keys() | have.keys(), key=lambda k: (str(k[0]), k[1])):
            booked = have.get(key, [])
            time_of = when.get(key) or booked[0].event_time
            if time_of.date() < since:
                continue
            if sum((signed(e) for e in booked), Decimal(0)) == want.get(key, Decimal(0)):
                continue
            gone += booked
            amount = want.get(key, Decimal(0))
            if amount:
                cls = TaxPaid if amount > 0 else TaxRefund
                new.append(
                    cls(portfolio_id=pid, event_time=time_of, amount=Money(abs(amount), "EUR"),
                        kind=key[1], causation_id=key[0])
                )  # fmt: skip
        new.sort(key=lambda e: (e.event_time, str(e.causation_id), e.kind))
        return gone, [*new]

    def _cover_taxes(
        self, pid: str, after: list[LedgerEvent], tax_gone: list[LedgerEvent],
        tax_new: list[LedgerEvent], cancels: bool,
    ) -> tuple[list[LedgerEvent], list[LedgerEvent]]:  # fmt: skip
        """Pay in what cash no longer covers of an estimated tax once a booking is cancelled.

        § 44 Abs. 1 Satz 7 EStG (for the Vorabpauschale via Abs. 1b): the investor provides the
        missing amount to the paying agent, as the year turn assumes too
        (``sim.engine._book_advance_tax``). Such a payment is an estimate: it is reversed again
        when a later booking makes it unnecessary. A new booking alone never creates or raises one,
        it is refused for lack of cash.
        """
        dropped = {e.sequence for e in tax_gone}
        kept = [e for e in after if e.sequence not in dropped]
        held = [e for e in kept if _paid_in_for_tax(e)]
        rows = sorted(
            [*(e for e in kept if not _paid_in_for_tax(e)), *tax_new], key=lambda e: e.event_time
        )
        state = LedgerState(pid, allow_negative_cash=True)
        need: dict[datetime, Decimal] = {}
        tax_cash = Decimal(0)  # tax events count for cash only; the new ones have no sequence yet
        for at, group in groupby(rows, key=lambda e: e.event_time):
            taxed = False
            for e in group:
                if isinstance(e, TaxPaid | TaxRefund):
                    tax_cash += e.amount.amount * (-1 if isinstance(e, TaxPaid) else 1)
                    taxed = taxed or (isinstance(e, TaxPaid) and e.source == SOURCE_SIM)
                else:
                    state.apply(e)
            cash = state.cash.get("EUR", Decimal(0)) + tax_cash
            missing = -cash - sum(need.values(), Decimal(0))
            if taxed and missing > 0:
                need[at] = missing
        have = {e.event_time: e.amount.amount for e in held if isinstance(e, Deposit)}
        # Without a cancellation an earlier payment may shrink, never grow.
        shrinks = bool(held) and all(v <= have.get(at, Decimal(0)) for at, v in need.items())
        if need == have or not (cancels or shrinks):
            return tax_gone, tax_new
        # The payment must precede its taxes in the ledger: they are booked again after it.
        moved = [
            e for e in kept
            if isinstance(e, TaxPaid | TaxRefund) and e.source == SOURCE_SIM
            and e.event_time in need
        ]  # fmt: skip
        paid: list[LedgerEvent] = [
            Deposit(portfolio_id=pid, event_time=at, amount=Money(amount, "EUR"),
                    causation_id=f"{TAX_PAID_IN}{at.date().isoformat()}")
            for at, amount in need.items()
        ]  # fmt: skip
        new = sorted(
            [*paid, *moved, *tax_new],
            key=lambda e: (e.event_time, not isinstance(e, Deposit)),
        )
        return [*tax_gone, *held, *moved], new

    # -- valuations ------------------------------------------------------------------
    def restate(self, pid: str, from_day: date) -> None:
        """Value every stored day from ``from_day`` on again: the ledger of those days changed."""
        cfg = self.sim.config(pid)
        events = self.ledger.events(pid)
        portfolio = self.ledger.get_portfolio(pid)
        with self.engine.connect() as c:
            days = [
                date.fromisoformat(r[0])
                for r in c.execute(
                    text("SELECT day FROM valuation_snapshot WHERE portfolio_id=:p AND day>=:d "
                         "ORDER BY day"),
                    {"p": pid, "d": from_day.isoformat()},
                )
            ]  # fmt: skip
        store = self.store.cached()
        state = LedgerState(pid, portfolio.allow_negative_cash)
        applied = 0
        rows = []
        for day in days:
            while applied < len(events) and events[applied].event_time.date() <= day:
                state.apply(events[applied])
                applied += 1
            val = _value(
                self.engine, store, cfg, events, state, portfolio.base_currency, day
            )  # fmt: skip
            positions = sum(val.values.values(), Decimal(0))
            rows.append(
                {"p": pid, "d": day.isoformat(), "c": int(val.cash.scaleb(2)),
                 "v": int(positions.scaleb(2)), "t": int((val.cash + positions).scaleb(2)),
                 "u": len(val.unpriced)}
            )  # fmt: skip
        with self.engine.begin() as c:
            for r in rows:
                c.execute(
                    text("UPDATE valuation_snapshot SET cash_cents=:c, positions_cents=:v, "
                         "total_cents=:t, unpriced=:u WHERE portfolio_id=:p AND day=:d"),
                    r,
                )  # fmt: skip


__all__ = ["KINDS", "Booked", "RealBooking", "RealBookingError", "RealBookings"]
