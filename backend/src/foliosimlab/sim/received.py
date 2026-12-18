"""Instruments held without being configured: shares received through corporate actions.

A spin-off or a stock-for-stock merger hands out shares of an instrument that is not part of the
configuration. Everything that values, prices or updates holdings has to include it.
"""

from collections.abc import Iterable
from datetime import date

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import LedgerEvent, SpinOff, StockMerger
from foliosimlab.core.instruments import Instrument
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.data.store import MarketStore

_HANDS_OUT_SHARES = (CorporateActionKind.SPIN_OFF, CorporateActionKind.STOCK_MERGER)


def instrument_map(
    ledger: LedgerService, configured: Iterable[str], events: Iterable[LedgerEvent]
) -> dict[str, Instrument]:
    """Configured instruments plus those received through ledger events."""
    ids = list(configured)
    for e in events:
        if isinstance(e, SpinOff):
            ids.append(e.child_instrument_id)
        elif isinstance(e, StockMerger):
            ids.append(e.new_instrument_id)
    return {i: ledger.get_instrument(i) for i in dict.fromkeys(ids)}


def announced_instruments(
    store: MarketStore, instrument_ids: Iterable[str], as_of: date = date.max
) -> dict[str, date]:
    """Instruments the stored corporate actions of ``instrument_ids`` hand out, transitively.

    Maps each one (not among ``instrument_ids``) to the earliest ex-date (up to ``as_of``) on
    which it can be received. Used where no ledger event exists yet: data refresh and scratch
    ledgers. It says nothing about holdings; the simulation clock (``sim.clock.Clock``) does.
    """
    known = set(instrument_ids)
    found: dict[str, date] = {}
    todo = [(i, date.min) for i in sorted(known)]
    while todo:
        iid, held_from = todo.pop()
        for a in store.corporate_actions(iid, as_of):
            new = a.child_instrument_id
            if a.kind not in _HANDS_OUT_SHARES or new is None or new in known:
                continue
            since = max(held_from, a.ex_date)
            if new not in found or since < found[new]:
                found[new] = since
                todo.append((new, since))
    return found
