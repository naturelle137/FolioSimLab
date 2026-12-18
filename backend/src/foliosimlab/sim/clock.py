"""Simulation clock: trading days from the bars of the universe, savings-plan due dates."""

from __future__ import annotations

import calendar
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import date, timedelta
from decimal import Decimal

from foliosimlab.data.ports import CorporateAction, CorporateActionKind
from foliosimlab.data.store import MarketStore

# Same-day order: split, spin-off, dividend (on the post-split quantity), then the
# actions that end the position.
_ACTION_ORDER = {
    CorporateActionKind.SPLIT: 0,
    CorporateActionKind.SPIN_OFF: 1,
    CorporateActionKind.DIVIDEND: 2,
    CorporateActionKind.STOCK_MERGER: 3,
    CorporateActionKind.CASH_MERGER: 3,
    CorporateActionKind.DELISTING: 3,
}


def trading_days(
    store: MarketStore, instrument_ids: Iterable[str], after: date | None, until: date | None
) -> list[date]:
    """Union of the bar days of all instruments in ``(after, until]``, ascending.

    Every instrument keeps its own calendar (no shared exchange calendar is
    assumed); an instrument without a bar on a clock day simply cannot trade
    that day. ``until=None`` means the latest available bar.
    """
    days: set[date] = set()
    for iid in instrument_ids:
        days.update(store.bar_dates(iid))
    return sorted(d for d in days if (after is None or d > after) and (until is None or d <= until))


def pending_actions(
    store: MarketStore, instrument_id: str, after: date, as_of: date
) -> list[CorporateAction]:
    """Actions with an ex-date in ``(after, as_of]`` in the order they are applied.

    Duplicates from several providers collapse to one per (ex-date, kind), the
    provider with the smallest id winning.
    """
    seen: dict[tuple[date, CorporateActionKind], CorporateAction] = {}
    found = sorted(
        store.corporate_actions(instrument_id, as_of),
        key=lambda a: (a.ex_date, a.kind.value, a.provider),
    )
    for a in found:
        if a.ex_date > after:
            seen.setdefault((a.ex_date, a.kind), a)
    return sorted(seen.values(), key=lambda a: (a.ex_date, _ACTION_ORDER[a.kind]))


# Whether the engine would apply a corporate action to ``quantity`` shares of an instrument.
Accepts = Callable[[str, CorporateAction, Decimal], bool]


class Clock:
    """The trading days of one portfolio, which depend on what it holds.

    Configured instruments tick on every bar day. A received share ticks only while it
    is held. A share about to be received ticks from the ex-date on if the holding is
    there and the action would be applied, so that the hand-out also happens when the
    old share has stopped trading.
    """

    def __init__(
        self,
        store: MarketStore,
        configured: Iterable[str],
        accepts: Accepts,
        until: date | None = None,
    ) -> None:
        self.store, self.accepts, self.until = store, accepts, until
        self.configured = frozenset(configured)
        self.days = trading_days(store, self.configured, None, until)
        self._bars: dict[str, list[date]] = {}
        self._merged: dict[frozenset[tuple[str, date]], list[date]] = {}

    def next_day(self, after: date, held: Mapping[str, Decimal]) -> date | None:
        """The first clock day after ``after``, given the positions held at its end."""
        best = _first(self.days, after + timedelta(days=1))
        for iid in self._received(held):
            best = _earlier(best, _first(self._bar_days(iid), after + timedelta(days=1)))
        for child, ex_date in self._hand_outs(after, held, best):
            best = _earlier(best, _first(self._bar_days(child), ex_date))
        return best

    def known_days(self, after: date, held: Mapping[str, Decimal]) -> list[date]:
        """Clock days after ``after`` as far as today's positions tell (progress total)."""
        days = self._calendar(after, held)
        return days[bisect_right(days, after) :]

    def count_after(self, after: date, held: Mapping[str, Decimal]) -> int:
        """``len(known_days(...))`` without copying the calendar (called every day)."""
        days = self._calendar(after, held)
        return len(days) - bisect_right(days, after)

    def _calendar(self, after: date, held: Mapping[str, Decimal]) -> list[date]:
        """Configured days merged with those of held and pending shares (built once per set)."""
        extra = frozenset(
            [(i, date.min) for i in self._received(held)] + list(self._hand_outs(after, held, None))
        )
        if not extra:
            return self.days
        if extra not in self._merged:
            days = set(self.days)
            for iid, since in extra:
                days.update(d for d in self._bar_days(iid) if d >= since)
            self._merged[extra] = sorted(days)
        return self._merged[extra]

    def _received(self, held: Mapping[str, Decimal]) -> list[str]:
        return [i for i, q in held.items() if q > 0 and i not in self.configured]

    def _bar_days(self, iid: str) -> list[date]:
        if iid not in self._bars:
            self._bars[iid] = trading_days(self.store, [iid], None, self.until)
        return self._bars[iid]

    def _hand_outs(
        self, after: date, held: Mapping[str, Decimal], before: date | None
    ) -> Iterator[tuple[str, date]]:
        """(share, ex-date) of the hand-outs the positions are still going to receive."""
        for iid, quantity in held.items():
            if quantity <= 0:
                continue
            for a in pending_actions(self.store, iid, after, self.until or date.max):
                if before is not None and a.ex_date >= before:
                    break  # cannot bring the next day forward
                if a.kind is CorporateActionKind.SPLIT:
                    quantity *= a.value
                elif a.kind is CorporateActionKind.DIVIDEND or not self.accepts(iid, a, quantity):
                    continue
                elif a.child_instrument_id is not None:
                    yield a.child_instrument_id, a.ex_date
                if a.kind not in (CorporateActionKind.SPLIT, CorporateActionKind.SPIN_OFF):
                    break  # the position ends here


def _first(days: list[date], start: date) -> date | None:
    i = bisect_left(days, start)
    return days[i] if i < len(days) else None


def _earlier(a: date | None, b: date | None) -> date | None:
    return b if a is None or (b is not None and b < a) else a


def savings_due_date(year: int, month: int, savings_day: int) -> date:
    """Due date of the month's savings instalment (clamped to the month end)."""
    return date(year, month, min(savings_day, calendar.monthrange(year, month)[1]))


def savings_key(day: date) -> str:
    return f"savings:{day.year:04d}-{day.month:02d}"
