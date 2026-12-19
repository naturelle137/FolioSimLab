"""Existing depot: CSV of opening positions and the valuation of positions not tradable."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from foliosimlab.data.ports import CorporateActionKind, effective_actions
from foliosimlab.data.store import AsOfResult, AsOfStatus, MarketStore
from foliosimlab.sim.config import OpeningPosition, SimConfig

CSV_COLUMNS = ("isin", "quantity", "avg_cost")
CSV_OPTIONAL = ("acquired",)
CSV_MAX_ROWS = 500
_ANY_AGE = 100_000  # days: the last known close of a position without a market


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
    store: MarketStore, cfg: SimConfig, instrument_id: str, day: date, max_staleness: int
) -> AsOfResult:
    """The price a position of this portfolio is valued at on ``day``.

    Tradable positions: the latest close on or before ``day`` within ``max_staleness`` days.
    A close of an opening position from before the start date is adjusted for the splits
    between it and the start date, whose quantity already counts them.
    Positions marked not tradable: the user's manual price (per share as held at the start
    date), else the last known close however old. Splits after the price are applied to it.
    Nothing else is invented: without either, the position is unpriced.
    """
    position = cfg.locked().get(instrument_id)
    if position is None:
        r = store.price_as_of(instrument_id, day, max_staleness)
        if (
            r.close is None
            or r.bar_date is None
            or r.bar_date >= cfg.start_date
            or all(p.instrument_id != instrument_id for p in cfg.opening_positions)
        ):
            return r
        before_start = cfg.start_date - timedelta(days=1)
        return replace(r, close=_split_adjusted(store, instrument_id, r.close, r.bar_date,
                                                before_start))  # fmt: skip
    if position.manual_price is not None:
        close, since = position.manual_price, cfg.start_date - timedelta(days=1)
        bar_date: date | None = None
        provider: str | None = "manual"
    else:
        last = store.price_as_of(instrument_id, day, _ANY_AGE)
        if last.close is None or last.bar_date is None:
            return last
        close, since = last.close, last.bar_date
        bar_date, provider = last.bar_date, last.provider
    close = _split_adjusted(store, instrument_id, close, since, day)
    return AsOfResult(AsOfStatus.OK, day, bar_date, close, None, 0, provider)


def _split_adjusted(
    store: MarketStore, instrument_id: str, close: Decimal, since: date, until: date
) -> Decimal:
    """``close`` divided by the splits with an ex-date in ``(since, until]``."""
    for a in effective_actions(store.corporate_actions(instrument_id, until)):
        if a.kind is CorporateActionKind.SPLIT and a.value > 0 and a.ex_date > since:
            close = close / a.value
    return close
