"""Which corporate actions the simulation still has to apply, and who is entitled to them.

An action that reaches the app after its ex-date was already simulated (a failed provider
call, a missing row, a later CSV import) is booked on the current clock day. It is *handled*
once a ledger event or decision record names its instrument, ex-date and kind, whichever
provider delivered it (rejected actions included). Entitlement follows the ex-date: the
units held before it, not units bought later.

If an update brings such an action but no new clock day, it is booked on the last simulated
day, after that day's orders. Each such run is one batch, numbered from 1 per day
(``after_close``); a replay books the same batches in the same order.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from foliosimlab.core.events import (
    ACTION_REF_PREFIX,
    Buy,
    CashMerger,
    Delisting,
    DividendPaid,
    LedgerEvent,
    Sell,
    SpinOff,
    Split,
    StockMerger,
    TransferIn,
    effective_day,
    parse_ref,
)
from foliosimlab.core.ledger import LedgerState
from foliosimlab.data.ports import CorporateAction, CorporateActionKind, effective_actions
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import DecisionRecord

# Same-day order: split, spin-off, dividend (on the post-split quantity), then the
# actions that end the position.
ACTION_ORDER = {
    CorporateActionKind.SPLIT: 0,
    CorporateActionKind.SPIN_OFF: 1,
    CorporateActionKind.DIVIDEND: 2,
    CorporateActionKind.STOCK_MERGER: 3,
    CorporateActionKind.CASH_MERGER: 3,
    CorporateActionKind.DELISTING: 3,
}

# (instrument, ex-date, kind): the identity of an action, independent of the provider.
Key = tuple[str, date, str]

_MOVES_UNITS = (TransferIn, Buy, Sell, Split, SpinOff, StockMerger, Delisting, CashMerger)
_Traded = Buy | Sell | Split | SpinOff | StockMerger | Delisting | CashMerger


def action_ref(a: CorporateAction) -> str:
    """``data_ref`` of the events and records an action causes."""
    return (
        f"{ACTION_REF_PREFIX}{a.provider}:{a.instrument_id}:{a.ex_date.isoformat()}:{a.kind.value}"
    )


class ActionBook:
    """The corporate actions of one portfolio: handled, due and who is entitled.

    ``since`` is the first ex-date that may be booked late (the cut-over of portfolios
    simulated by an earlier version). ``known`` replays a recorded history: the day each
    action was booked (``None``: never), see :meth:`booking_days`; ``after_close`` has the
    batch of those booked after the orders of their day.
    """

    def __init__(
        self,
        portfolio_id: str,
        store: MarketStore,
        events: Iterable[LedgerEvent],
        decisions: Iterable[DecisionRecord],
        since: date,
        known: Mapping[Key, date | None] | None = None,
        after_close: Mapping[Key, int] | None = None,
    ) -> None:
        self.portfolio_id, self.store, self.since = portfolio_id, store, since
        self.known = known or {}
        self.after_close = after_close or {}
        self.booked_after_close: dict[Key, int] = {}
        self.events: list[LedgerEvent] = []
        self.handled: dict[Key, date] = {}  # booking day
        self._cache: dict[Key, Decimal] = {}
        self.add(events, decisions)

    def add(self, events: Iterable[LedgerEvent], decisions: Iterable[DecisionRecord]) -> None:
        """Take over what was booked."""
        for e in events:
            self.events.append(e)
            key = parse_ref(e.data_ref)
            if key is not None:
                self.handled.setdefault(key, e.event_time.date())
                self._cache.clear()
        for d in decisions:
            key = parse_ref(d.payload.get("data_ref"))
            if key is not None:
                self.handled.setdefault(key, d.day)
                if batch := d.payload.get("after_close"):
                    self.booked_after_close[key] = batch

    def _actions(self, instrument_id: str, as_of: date) -> list[CorporateAction]:
        return sorted(
            effective_actions(self.store.corporate_actions(instrument_id, as_of)),
            key=lambda a: (a.ex_date, ACTION_ORDER[a.kind]),
        )

    def unbooked_splits(self, day: date, batch: int = 0) -> set[tuple[str, date]]:
        """In a replay: splits the original had not booked by ``day`` (and ``batch``)."""
        return {
            (iid, ex_date)
            for (iid, ex_date, kind), booked in self.known.items()
            if kind == CorporateActionKind.SPLIT.value
            and (
                booked is None
                or booked > day
                or (booked == day and self.after_close.get((iid, ex_date, kind), 0) > batch)
            )
        }

    def due(
        self, instrument_id: str, prev: date, as_of: date, batch: int = 0
    ) -> list[tuple[CorporateAction, date]]:
        """Actions to apply after ``prev``, in order, each with the first day it can be applied.

        On time: ex-date in ``(prev, as_of]``. Late: ex-date from ``since`` up to ``prev``,
        not handled yet and held before the ex-date. ``batch`` numbers a booking after the
        orders of a day (0: the regular step); a replay holds back ``after_close`` actions
        until their batch.
        """
        out: list[tuple[CorporateAction, date]] = []
        first = prev + timedelta(days=1) if prev < date.max else prev
        for a in self._actions(instrument_id, as_of):
            key = (instrument_id, a.ex_date, a.kind.value)
            booked = self.known.get(key, date.min)
            if booked is None or booked > as_of or self.after_close.get(key, batch) != batch:
                continue
            if a.ex_date <= prev and (
                a.ex_date < self.since or key in self.handled or self.entitled(a) <= 0
            ):
                continue
            out.append((a, max(a.ex_date, first, booked)))
        return out

    def entitled(self, a: CorporateAction, today: Sequence[LedgerEvent] = ()) -> Decimal:
        """Units held before the ex-date of ``a``, in the share units valid on that day.

        Replays the trades dated before the ex-date and the corporate actions that precede
        ``a`` (by ex-date and kind), also those booked late.
        """
        key = (a.instrument_id, a.ex_date, a.kind.value)
        fresh = any(parse_ref(e.data_ref) for e in today)
        if not fresh and key in self._cache:
            return self._cache[key]
        state = LedgerState(self.portfolio_id, allow_negative_cash=True)
        rank = (a.ex_date, ACTION_ORDER[a.kind])
        for e in (*self.events, *today):
            if not isinstance(e, _MOVES_UNITS):
                continue
            ref = parse_ref(e.data_ref)
            if ref is None:
                if not isinstance(e, TransferIn) and e.event_time.date() >= a.ex_date:
                    continue
            elif (ref[1], ACTION_ORDER[CorporateActionKind(ref[2])]) >= rank:
                continue
            state.apply(replace(e, sequence=state.last_sequence + 1))
        units = state.position(a.instrument_id)
        if not fresh:
            self._cache[key] = units
        return units

    def changed_since(self, a: CorporateAction, today: Sequence[LedgerEvent] = ()) -> bool:
        """Whether the position was changed on or after the ex-date in a way that a late
        booking of ``a`` cannot take into account.

        Purchases are no obstacle to a split or spin-off (they are excluded by their date),
        and another split commutes with a split. Shares received through a merger or
        spin-off keep their older acquisition date, so they cannot be excluded that way.
        """
        iid = a.instrument_id
        for e in (*self.events, *today):
            if not isinstance(e, _Traded) or effective_day(e) < a.ex_date:
                continue
            if (isinstance(e, SpinOff) and e.child_instrument_id == iid) or (
                isinstance(e, StockMerger) and e.new_instrument_id == iid
            ):
                return True
            if e.instrument_id != iid:
                continue
            if a.kind is CorporateActionKind.SPLIT and isinstance(e, Buy | Split):
                continue
            if a.kind is CorporateActionKind.SPIN_OFF and isinstance(e, Buy):
                continue
            return True
        return False

    def split_factor_after(self, a: CorporateAction, today: Sequence[LedgerEvent] = ()) -> Decimal:
        """Units today per unit on the ex-date of ``a``, from the splits booked since."""
        factor = Decimal(1)
        for e in (*self.events, *today):
            if (
                isinstance(e, Split)
                and e.instrument_id == a.instrument_id
                and effective_day(e) > a.ex_date
            ):
                factor = factor * e.numerator / e.denominator
        return factor

    def received_share_changed(self, a: CorporateAction, day: date, batch: int = 0) -> bool:
        """Whether the share a late ``a`` hands out has had a split or another structural
        action from its ex-date up to ``day``; the ratio of ``a`` counts units before it.

        Reads the store, not only booked events: while the share was not held, such an action
        caused no event. A replay skips actions that were not booked by ``day`` originally, or
        only in a later batch of that day.
        """
        iid = a.child_instrument_id
        if a.kind not in (CorporateActionKind.SPIN_OFF, CorporateActionKind.STOCK_MERGER):
            return False
        if iid is None:  # incomplete data, refused by the engine
            return False
        for x in self._actions(iid, day):
            if x.kind is CorporateActionKind.DIVIDEND or x.ex_date < a.ex_date:
                continue
            key = (iid, x.ex_date, x.kind.value)
            booked = self.known.get(key, date.min)
            later_batch = booked == day and self.after_close.get(key, 0) > batch
            if booked is not None and booked <= day and not later_batch:
                return True
        return False

    def dividends_from(
        self, instrument_id: str, ex_date: date, today: Sequence[LedgerEvent] = ()
    ) -> list[date]:
        """Ex-dates from ``ex_date`` on whose dividends of ``instrument_id`` are booked."""
        return sorted(
            {
                effective_day(e)
                for e in (*self.events, *today)
                if isinstance(e, DividendPaid)
                and e.instrument_id == instrument_id
                and effective_day(e) >= ex_date
            }
        )

    def closing_batches(self, day: date) -> list[int]:
        """The batches a replay has to book after the orders of ``day``, in order."""
        return sorted({n for key, n in self.after_close.items() if self.known.get(key) == day})

    def booking_days(self, instrument_ids: Iterable[str], until: date) -> dict[Key, date | None]:
        """For a replay up to ``until``: when each action was booked (``None``: it was due
        then, but not booked). Actions never due to this history stay free."""
        out: dict[Key, date | None] = dict(self.handled)
        for iid in instrument_ids:
            for a in self._actions(iid, until):
                key = (iid, a.ex_date, a.kind.value)
                if key not in out and self.entitled(a) > 0:
                    out[key] = None
        return out
