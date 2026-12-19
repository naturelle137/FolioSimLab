"""Existing depot: CSV of opening positions and the valuation of positions not tradable."""

from __future__ import annotations

import csv
import io
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from foliosimlab.core.events import LedgerEvent, Split, parse_ref
from foliosimlab.data.ports import CorporateActionKind, effective_actions
from foliosimlab.data.store import AsOfResult, AsOfStatus, MarketStore
from foliosimlab.sim.config import OpeningPosition, SimConfig

CSV_COLUMNS = ("isin", "quantity", "avg_cost")
CSV_OPTIONAL = ("acquired",)
CSV_MAX_ROWS = 500
_ANY_AGE = 100_000  # days: the last known close of a position without a market
SplitKey = tuple[str, date]  # instrument id, ex-date


class OpeningCsvError(ValueError):
    """The CSV is rejected as a whole; the message is ``opening.csv_invalid:<line>:<code>``."""

    def __init__(self, line: int, code: str) -> None:
        super().__init__(f"opening.csv_invalid:{line}:{code}")


@dataclass(frozen=True, slots=True)
class CsvRow:
    isin: str
    quantity: Decimal
    avg_cost: Decimal
    acquired: date | None


def parse_opening_csv(content: str) -> list[CsvRow]:
    """``isin,quantity,avg_cost[,acquired]``: header row, ``.`` decimals, ISO dates."""
    reader = csv.reader(io.StringIO(content.removeprefix("\ufeff")), strict=True)
    out: list[CsvRow] = []
    header: list[str] = []
    try:
        for cells in reader:
            values = [c.strip() for c in cells]
            if not any(values):
                continue
            if not header:
                header = [v.lower() for v in values]
                if len(set(header)) != len(header) or not (
                    set(CSV_COLUMNS) <= set(header) <= {*CSV_COLUMNS, *CSV_OPTIONAL}
                ):
                    raise OpeningCsvError(reader.line_num, "header")
                continue
            if len(values) != len(header):
                raise OpeningCsvError(reader.line_num, "columns")
            out.append(_row(reader.line_num, dict(zip(header, values, strict=True))))
            if len(out) > CSV_MAX_ROWS:
                raise OpeningCsvError(reader.line_num, "too_many_rows")
    except csv.Error:
        raise OpeningCsvError(reader.line_num, "columns") from None
    if not out:
        raise OpeningCsvError(1, "empty")
    return out


def _row(line: int, row: dict[str, str]) -> CsvRow:
    isin = row["isin"].upper()
    if not isin:
        raise OpeningCsvError(line, "isin")
    numbers: dict[str, Decimal] = {}
    for name in ("quantity", "avg_cost"):
        try:
            numbers[name] = Decimal(row[name])
        except InvalidOperation:
            raise OpeningCsvError(line, name) from None
    try:
        acquired = date.fromisoformat(row["acquired"]) if row.get("acquired") else None
    except ValueError:
        raise OpeningCsvError(line, "acquired") from None
    for name, probe in (("quantity", (numbers["quantity"], Decimal(0))),
                        ("avg_cost", (Decimal(1), numbers["avg_cost"]))):  # fmt: skip
        try:
            OpeningPosition(isin, *probe)  # the one rule for valid numbers
        except (ValueError, ArithmeticError):
            raise OpeningCsvError(line, name) from None
    return CsvRow(isin, numbers["quantity"], numbers["avg_cost"], acquired)


def price_at(
    store: MarketStore,
    cfg: SimConfig,
    instrument_id: str,
    day: date,
    max_staleness: int,
    *,
    unbooked: Collection[SplitKey] = frozenset(),
    share_day: date | None = None,
) -> AsOfResult:
    """The price a position of this portfolio is valued at on ``day``.

    Tradable positions: the latest close on or before ``day`` within ``max_staleness`` days.
    Positions marked not tradable: the user's manual price (per share as held at the start
    date), else the last known close however old.
    The price is per share as held on ``share_day`` (default: ``day``): a close carried over a
    split's ex-date (the exchange was closed) is divided by the ratio, a close on or after
    the ex-date already is in the new shares. ``unbooked``: splits the quantity being valued
    does not count (see :func:`unbooked_splits`).
    Nothing else is invented: without either, the position is unpriced.
    """
    share_day = share_day or day
    position = cfg.locked().get(instrument_id)
    if position is not None and position.manual_price is not None:
        since = cfg.start_date - timedelta(days=1)
        close = _split_adjusted(
            store, instrument_id, position.manual_price, since, share_day, unbooked
        )
        return AsOfResult(AsOfStatus.OK, day, None, close, None, 0, "manual")
    r = store.price_as_of(instrument_id, day, max_staleness if position is None else _ANY_AGE)
    if r.close is None or r.bar_date is None:
        return r
    close = _split_adjusted(store, instrument_id, r.close, r.bar_date, share_day, unbooked)
    if position is None:
        return replace(r, close=close)
    return AsOfResult(AsOfStatus.OK, day, r.bar_date, close, None, 0, r.provider)


def unbooked_splits(events: Iterable[LedgerEvent], day: date) -> set[SplitKey]:
    """Splits booked only after ``day`` (known late): the quantity of ``day`` is without them."""
    out: set[SplitKey] = set()
    for e in events:
        if not isinstance(e, Split) or e.event_time.date() <= day:
            continue
        if ref := parse_ref(e.data_ref):
            out.add((e.instrument_id, ref[1]))
    return out


def _split_adjusted(
    store: MarketStore,
    instrument_id: str,
    close: Decimal,
    since: date,
    until: date,
    unbooked: Collection[SplitKey],
) -> Decimal:
    """``close``, per share as held on ``since``, restated per share as held on ``until``:
    divided by the splits with an ex-date in ``(since, until]``, multiplied by those in
    ``(until, since]``."""
    if since == until:  # the close of the valuation day itself
        return close
    first, last = min(since, until), max(since, until)
    ratio = Decimal(1)
    for a in effective_actions(store.corporate_actions(instrument_id, last)):
        if (
            a.kind is CorporateActionKind.SPLIT
            and a.value > 0
            and a.ex_date > first
            and (instrument_id, a.ex_date) not in unbooked
        ):
            ratio *= a.value
    return close / ratio if since <= until else close * ratio
