"""Closes for return calculations (projection, optimiser)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.data.store import MarketStore


def return_closes(
    store: MarketStore, instrument_id: str, as_of: date
) -> tuple[dict[date, Decimal], bool]:
    """Close per day up to ``as_of`` (latest provider per day) and whether it is adjusted.

    If every bar carries a factor: ``close * adj_factor`` (splits and dividends). Otherwise
    ``False``: price returns only, raw closes divided by the splits recorded up to ``as_of``
    (one per ex-date, so a split reported by two providers counts once).
    """
    bars = {b.day: b for b in store.bars(instrument_id) if b.day <= as_of}
    factors = {d: b.adj_factor for d, b in bars.items() if b.adj_factor is not None}
    if bars and len(factors) == len(bars):
        return {d: bars[d].close * factors[d] for d in sorted(bars)}, True
    splits: dict[date, Decimal] = {}
    for a in store.corporate_actions(instrument_id, as_of):  # ordered: smallest provider first
        if a.kind is CorporateActionKind.SPLIT and a.value > 0:
            splits.setdefault(a.ex_date, a.value)
    closes: dict[date, Decimal] = {}
    for day in sorted(bars):
        close = bars[day].close
        for ex_date, ratio in splits.items():
            if day < ex_date:
                close /= ratio
        closes[day] = close
    return closes, False
