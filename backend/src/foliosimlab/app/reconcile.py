"""Reconcile a real depot with the broker's depot statement (#380).

The user re-imports the statement; per position the ledger as of the statement date is compared
with it: units and cost basis. Chosen differences are booked as ``PositionCorrection`` events
(real, #360): units and cost basis only, no cash and no sale. After booking, the same statement
shows no difference, and holdings, lots and tax pots follow from a replay. Nothing is sent to or
read from a broker; a file in an unknown format or with an unreadable row is refused with line and
reason and nothing is booked.

A cost difference below one cent is no difference (the statement shows the average cost
rounded). A broker position whose ISIN is not in the instrument master cannot be booked
(instruments are never invented); it is listed as ``unknown_isin``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any, Literal

from foliosimlab.app.instrument_registry import TYPES, ledger_instrument, register
from foliosimlab.app.real_booking import RealBookingError, RealBookings
from foliosimlab.core.events import PositionCorrection
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import Money, round_cents
from foliosimlab.data.depot_export import DepotExport, parse_depot_export
from foliosimlab.data.instruments import InstrumentMaster

Status = Literal[
    "match", "quantity", "cost", "quantity_cost", "missing_in_app", "extra_in_app", "unknown_isin"
]
COST_TOLERANCE = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class PositionDiff:
    isin: str
    instrument_id: str | None
    name: str | None
    status: Status
    app_quantity: Decimal
    broker_quantity: Decimal
    app_cost: Decimal  # total cost basis, EUR
    broker_cost: Decimal
    bookable: bool

    @property
    def quantity_delta(self) -> Decimal:
        return self.broker_quantity - self.app_quantity

    @property
    def cost_delta(self) -> Decimal:
        return self.broker_cost - self.app_cost

    def out(self) -> dict[str, Any]:
        def avg(cost: Decimal, qty: Decimal) -> str | None:
            return str(round(cost / qty, 4)) if qty else None

        return {
            "isin": self.isin, "instrument_id": self.instrument_id, "name": self.name,
            "status": self.status, "bookable": self.bookable,
            "app_quantity": str(self.app_quantity), "broker_quantity": str(self.broker_quantity),
            "app_cost": str(self.app_cost), "broker_cost": str(self.broker_cost),
            "app_avg_cost": avg(self.app_cost, self.app_quantity),
            "broker_avg_cost": avg(self.broker_cost, self.broker_quantity),
            "quantity_delta": str(self.quantity_delta), "cost_delta": str(self.cost_delta),
            "text": self.text(),
        }  # fmt: skip

    def text(self) -> str:
        """Plain language (English); the user interface words it from ``status`` itself."""
        who = self.name or self.isin
        q, c = self.quantity_delta, self.cost_delta
        match self.status:
            case "match":
                return f"{who}: matches."
            case "missing_in_app":
                return f"{who}: the broker holds {self.broker_quantity}, the depot has none."
            case "extra_in_app":
                return f"{who}: the depot holds {self.app_quantity}, the broker none."
            case "unknown_isin":
                return f"{who}: ISIN not in the instrument list, cannot be booked."
            case "quantity":
                return (
                    f"{who}: {self.app_quantity} here, "
                    f"{self.broker_quantity} at the broker ({q:+})."
                )
            case "cost":
                return (
                    f"{who}: cost basis {self.app_cost} here, "
                    f"{self.broker_cost} at the broker ({c:+})."
                )
            case _:
                return (
                    f"{who}: {self.app_quantity} units at {self.app_cost} here, "
                    f"{self.broker_quantity} at {self.broker_cost} at the broker."
                )


@dataclass(slots=True)
class Reconciliation:
    format: str
    version: int
    as_of: date
    positions: list[PositionDiff] = field(default_factory=list)
    booked: list[int] = field(default_factory=list)  # sequences of the corrections

    def out(self) -> dict[str, Any]:
        diffs = [p for p in self.positions if p.status != "match"]
        return {
            "format": self.format, "format_version": self.version,
            "as_of": self.as_of.isoformat(),
            "matching": sum(p.status == "match" for p in self.positions),
            "differences": [p.out() for p in diffs],
            "matches": [p.out() for p in self.positions if p.status == "match"],
            "booked": self.booked,
        }  # fmt: skip


class Reconciler:
    def __init__(self, bookings: RealBookings, masters: InstrumentMaster) -> None:
        self.bookings, self.masters = bookings, masters
        self.ledger = bookings.ledger

    def diff(self, pid: str, content: str, as_of: date | None) -> Reconciliation:
        """Compare; nothing is booked. ``as_of`` wins over the date the file carries; neither:
        the last simulated day."""
        export = parse_depot_export(content)
        day, state = self._state(pid, as_of, export)
        return Reconciliation(export.format, export.version, day, self._compare(state, export))

    def book(
        self, pid: str, content: str, as_of: date | None, isins: list[str] | None
    ) -> Reconciliation:
        """Book the corrections of ``isins`` (``None``: every bookable difference), all or
        nothing; the result is the comparison afterwards."""
        export = parse_depot_export(content)
        day, state = self._state(pid, as_of, export)
        rec = Reconciliation(export.format, export.version, day, self._compare(state, export))
        wanted = None if isins is None else {i.strip().upper() for i in isins}
        chosen = [
            p for p in rec.positions if p.status != "match" and (wanted is None or p.isin in wanted)
        ]
        if wanted is not None:
            unknown = wanted - {p.isin for p in rec.positions if p.status != "match"}
            if unknown:
                raise RealBookingError(f"reconcile.no_difference:{sorted(unknown)[0]}")
        if wanted is None:
            chosen = [p for p in chosen if p.bookable]
        for p in chosen:
            if not p.bookable or p.instrument_id is None:
                raise RealBookingError(f"reconcile.not_bookable:{p.isin}")
        if not chosen:
            raise RealBookingError("reconcile.nothing_to_book")
        corrections = []
        for p in chosen:
            assert p.instrument_id is not None
            self._register(p.instrument_id)
            corrections.append(
                PositionCorrection(
                    portfolio_id=pid, event_time=datetime.now(UTC), instrument_id=p.instrument_id,
                    quantity=p.quantity_delta, cost=Money(p.cost_delta, "EUR"),
                )
            )  # fmt: skip
        done = self.bookings.correct(pid, day, corrections)
        _, state = self._state(pid, day, export)
        after = Reconciliation(export.format, export.version, day, self._compare(state, export))
        after.booked = done.sequences
        return after

    # -- internals -------------------------------------------------------------------
    def _state(self, pid: str, as_of: date | None, export: DepotExport) -> tuple[date, LedgerState]:
        day = as_of or export.as_of
        base, last = self.bookings._check_depot(pid, None)
        if base != "EUR":
            raise RealBookingError("real.currency_not_modelled")
        day = day or last
        if day > last:
            raise RealBookingError(f"real.after_last_day:{last.isoformat()}")
        if day < self.ledger.get_portfolio(pid).start_date:
            raise RealBookingError(
                f"real.before_start:{self.ledger.get_portfolio(pid).start_date.isoformat()}"
            )
        return day, self.ledger.state(pid, datetime.combine(day, time(23, 59, 59), tzinfo=UTC))

    def _register(self, instrument_id: str) -> None:
        m = self.masters.get(instrument_id)
        assert m is not None
        register(self.ledger, ledger_instrument(m))

    def _compare(self, state: LedgerState, export: DepotExport) -> list[PositionDiff]:
        by_isin = {m.isin.upper(): m for m in self.masters.list() if m.isin}
        held: dict[str, tuple[Decimal, Decimal]] = {}
        for lot in state.lots:
            q, c = held.get(lot.instrument_id, (Decimal(0), Decimal(0)))
            held[lot.instrument_id] = (q + lot.quantity, c + lot.cost)
        out: list[PositionDiff] = []
        seen: set[str] = set()
        for pos in export.positions:
            m = by_isin.get(pos.isin)
            iid = m.id if m else None
            if iid:
                seen.add(iid)
            q, c = held.get(iid, (Decimal(0), Decimal(0))) if iid else (Decimal(0), Decimal(0))
            bookable = m is not None and m.type in TYPES and m.currency == "EUR"
            out.append(
                _diff(pos.isin, iid, (m.name if m else None) or pos.name, q, c,
                      pos.quantity, pos.total_cost, bookable, m is None)
            )  # fmt: skip
        for iid, (q, c) in held.items():
            if iid in seen:
                continue
            inst = self.ledger.get_instrument(iid)
            m = self.masters.get(iid)
            out.append(
                _diff(inst.isin or iid, iid, m.name if m else None, q, c, Decimal(0), Decimal(0),
                      True, False)
            )  # fmt: skip
        return out


def _diff(
    isin: str, iid: str | None, name: str | None, app_q: Decimal, app_c: Decimal,
    broker_q: Decimal, broker_c: Decimal, bookable: bool, unknown: bool,
) -> PositionDiff:  # fmt: skip
    app_c, broker_c = round_cents(app_c), round_cents(broker_c)
    if app_q == 0 and broker_q > 0:
        status: Status = "missing_in_app"
    elif broker_q == 0 and app_q > 0:
        status = "extra_in_app"
    else:
        qty_differs = app_q != broker_q
        cost_differs = abs(app_c - broker_c) > COST_TOLERANCE
        status = (
            "quantity_cost" if qty_differs and cost_differs
            else "quantity" if qty_differs
            else "cost" if cost_differs else "match"
        )  # fmt: skip
    if unknown and status != "match":
        status = "unknown_isin"
    return PositionDiff(isin, iid, name, status, app_q, broker_q, app_c, broker_c,
                        bookable and not unknown)  # fmt: skip
