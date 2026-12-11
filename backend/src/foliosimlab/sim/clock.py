"""Simulation clock: trading days from the bars of the universe, savings-plan due dates."""

from __future__ import annotations

import calendar
from collections.abc import Iterable
from datetime import date

from foliosimlab.data.store import MarketStore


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


def savings_due_date(year: int, month: int, savings_day: int) -> date:
    """Due date of the month's savings instalment (clamped to the month end)."""
    return date(year, month, min(savings_day, calendar.monthrange(year, month)[1]))


def savings_key(day: date) -> str:
    return f"savings:{day.year:04d}-{day.month:02d}"
