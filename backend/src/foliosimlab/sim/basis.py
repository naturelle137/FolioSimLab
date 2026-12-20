"""The closes each ``advance`` of a portfolio could read, so that a replay reads the same (#246).

The market cache is not point-in-time: a bar can arrive after its day was simulated (failed
provider call, row not yet delivered) or be corrected by a later fetch. ``observe`` stores,
per instrument, every close a run found, with the first clock day of the first run that
found it. ``ReplayStore`` then shows each replayed day only what its run had seen. Entries
are only ever appended.

A close is keyed ``"<provider>|<day>"`` and holds ``[from, close]`` pairs; an empty ``from``
means "there since the instrument was first observed". Late actions booked without a new
clock day are runs of their own: their ``from`` is ``"<day>#<batch>"``, which sorts after the
day's regular run and before the next day.
"""

from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import replace
from datetime import date
from decimal import Decimal
from functools import cached_property
from pathlib import Path

from sqlalchemy import Engine, text

from foliosimlab.core.money import round_cents
from foliosimlab.data.ports import Bar
from foliosimlab.data.store import AsOfResult, CachedMarketStore, MarketStore
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.opening import SplitKey, price_at

Basis = dict[str, dict[str, list[list[str]]]]  # instrument -> close key -> [from, close]


def _run(day: date, batch: int) -> str:
    """The ``from`` of a run: ``batch`` > 0 numbers the late bookings after ``day``."""
    return f"{day.isoformat()}#{batch:06d}" if batch else day.isoformat()


def load(engine: Engine, portfolio_id: str) -> Basis:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT instrument_id, closes FROM sim_price_basis WHERE portfolio_id=:p"),
            {"p": portfolio_id},
        ).all()
    return {r.instrument_id: json.loads(r.closes) for r in rows}


def observe(
    engine: Engine,
    portfolio_id: str,
    store: MarketStore,
    instrument_ids: Iterable[str],
    basis: Basis,
    first_day: date,
    batch: int = 0,
) -> None:
    """Add the closes ``store`` holds now to ``basis`` and save what changed.

    ``first_day``: the first clock day of the run; only closes of an instrument seen for the
    first time are recorded as always known. ``batch``: see :func:`_run`.
    """
    changed: dict[str, str] = {}
    for iid in sorted(set(instrument_ids)):
        new = iid not in basis
        closes = basis.setdefault(iid, {})
        since = "" if new else _run(first_day, batch)
        dirty = new
        for bar in store.bars(iid):
            seen = closes.setdefault(f"{bar.provider}|{bar.day.isoformat()}", [])
            if not seen or Decimal(seen[-1][1]) != bar.close:
                seen.append([since, str(bar.close)])
                dirty = True
        if dirty:
            changed[iid] = json.dumps(closes, separators=(",", ":"))
    if not changed:
        return
    with engine.begin() as c:
        for iid, value in changed.items():
            c.execute(
                text(
                    "INSERT INTO sim_price_basis VALUES (:p,:i,:v) "
                    "ON CONFLICT (portfolio_id, instrument_id) DO UPDATE SET closes=:v"
                ),
                {"p": portfolio_id, "i": iid, "v": value},
            )


class ReplayStore(CachedMarketStore):
    """The market data as the recorded runs saw it on the day set by :meth:`set_day`.

    Instruments without a basis (never read by the portfolio, or simulated only by earlier
    versions) show the cache as it is. Corporate actions are not filtered: a replay books
    them on the days the original did (``sim.actions``).
    """

    def __init__(self, data_dir: Path, basis: Basis) -> None:
        super().__init__(data_dir)
        self.basis = basis
        self.run = _run(date.min, 0)
        self._changes = sorted(
            {f for closes in basis.values() for seen in closes.values() for f, _ in seen if f}
        )
        self._views: dict[str, list[tuple[Bar, int]]] = {}

    def set_day(self, day: date, batch: int = 0) -> bool:
        """Show the data of that run; True if it differs from the previous one's."""
        before = bisect_right(self._changes, self.run)
        self.run = _run(day, batch)
        if bisect_right(self._changes, self.run) == before:
            return False
        self._views.clear()
        self._daily.clear()
        return True

    def batches(self, day: date) -> list[int]:
        """The runs of ``day`` that found new closes: 0 (its regular run) and late batches."""
        prefix = f"{day.isoformat()}#"
        late = [int(c[len(prefix) :]) for c in self._changes if c.startswith(prefix)]
        return [0, *late]

    def _known(self, bar: Bar, closes: dict[str, list[list[str]]], run: str) -> Bar | None:
        """``bar`` as known in ``run``, or ``None`` if no run had found it by then."""
        value = None
        for since, close in closes.get(f"{bar.provider}|{bar.day.isoformat()}", ()):
            if since <= run:
                value = Decimal(close)
        if value is None:
            return None
        return bar if value == bar.close else replace(bar, close=value)

    def _series(self, instrument_id: str) -> list[tuple[Bar, int]]:
        closes = self.basis.get(instrument_id)
        if closes is None:
            return super()._series(instrument_id)
        if instrument_id not in self._views:
            self._views[instrument_id] = [
                (known, fetched)
                for bar, fetched in super()._series(instrument_id)
                if (known := self._known(bar, closes, self.run)) is not None
            ]
        return self._views[instrument_id]

    def bar_dates(self, instrument_id: str) -> list[date]:
        """Days that tick the clock: a bar that arrived after its day never made one."""
        closes = self.basis.get(instrument_id)
        bars = (b for b, _ in super()._series(instrument_id))
        return list(
            dict.fromkeys(
                b.day
                for b in bars
                if closes is None or self._known(b, closes, _run(b.day, 0)) is not None
            )
        )


class PricesChanged(Exception):
    """No known closes give the stored positions value of a day.

    ``missing``: at least one view lacks a price the stored value has.
    """

    def __init__(self, missing: bool) -> None:
        super().__init__(missing)
        self.missing = missing


class BookedPrices:
    """The prices that give the stored positions value of a day (#309, #310).

    The one rule for every figure shown next to a stored value. The cache answers almost
    every day. Where it does not give the stored value (a price added or changed since), the
    closes the runs of that day saw are read, latest first, as late bookings revalue a day.
    If those do not give it either (simulated before #246), there is no price: two prices are
    never mixed.
    """

    def __init__(
        self,
        engine: Engine,
        store: MarketStore,
        cfg: SimConfig,
        portfolio_id: str,
        max_staleness: int,
    ) -> None:
        self.engine, self.store, self.cfg = engine, store, cfg
        self.pid, self.max_staleness = portfolio_id, max_staleness

    @cached_property
    def seen(self) -> ReplayStore:
        return ReplayStore(self.store.data_dir, load(self.engine, self.pid))

    def __call__(
        self,
        positions: Mapping[str, Decimal],
        day: date,
        unbooked: Collection[SplitKey],
        positions_cents: int,
        unpriced: int = 0,
    ) -> dict[str, AsOfResult]:
        """``positions_cents`` and ``unpriced``: the stored figures of ``day``."""
        missing = False
        for store in self._views(day):
            prices = {
                iid: price_at(store, self.cfg, iid, day, self.max_staleness, unbooked=unbooked)
                for iid in positions
            }
            values = [
                round_cents(q * close)
                for iid, q in positions.items()
                if (close := prices[iid].close) is not None
            ]
            if len(positions) - len(values) != unpriced:
                missing = missing or len(positions) - len(values) > unpriced
            elif sum(values, Decimal(0)) == Decimal(positions_cents).scaleb(-2):
                return prices
        raise PricesChanged(missing)

    def _views(self, day: date) -> Iterator[MarketStore]:
        yield self.store
        for batch in reversed(self.seen.batches(day)):
            self.seen.set_day(day, batch)
            yield self.seen
