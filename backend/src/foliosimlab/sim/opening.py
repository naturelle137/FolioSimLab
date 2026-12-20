"""Existing depot: CSV of opening positions and the valuation of positions not tradable."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Protocol

from foliosimlab.core.events import LedgerEvent, Split, parse_ref
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import round_cents
from foliosimlab.data.ports import CorporateActionKind, effective_actions
from foliosimlab.data.store import AsOfResult, AsOfStatus, MarketStore
from foliosimlab.sim.config import OpeningPosition, SimConfig

CSV_COLUMNS = ("isin", "quantity", "avg_cost")
CSV_OPTIONAL = ("acquired",)
CSV_MAX_ROWS = 500
_ANY_AGE = 100_000  # days: the last known close of a position without a market
SplitKey = tuple[str, date]  # instrument id, ex-date
# Numbers of a ``;`` file: a decimal comma or point, no thousands separators.
_NUMBER = re.compile(r"[+-]?\d+(?:[.,]\d+)?", re.ASCII)
# "1.234" in a ``;`` file may be a thousand, as in the German form fields.
_AMBIGUOUS_POINT = re.compile(r"[+-]?\d{1,3}\.\d{3}", re.ASCII)
# A quoted "1,234" in a ``,`` file may be an English thousand; "0,125" cannot.
_AMBIGUOUS_COMMA = re.compile(r"[+-]?[1-9]\d{0,2},\d{3}", re.ASCII)
_GERMAN_DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})", re.ASCII)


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
    """``isin,quantity,avg_cost[,acquired]``; the header row decides the separator, ``,`` or ``;``.

    A German Excel saves ``;`` and a decimal comma. See ``docs/data-import.md`` for the numbers
    and dates accepted with either separator.
    """
    content = content.removeprefix("\ufeff")
    head = next((line for line in content.splitlines() if line.strip(' \t,;"')), "")
    delimiter = ";" if ";" in head else ","
    reader = csv.reader(io.StringIO(content), delimiter=delimiter, strict=True)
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
            row = dict(zip(header, values, strict=True))
            out.append(_row(reader.line_num, row, delimiter))
            if len(out) > CSV_MAX_ROWS:
                raise OpeningCsvError(reader.line_num, "too_many_rows")
    except csv.Error:
        raise OpeningCsvError(reader.line_num, "columns") from None
    if not out:
        raise OpeningCsvError(1, "empty")
    return out


def _number(text: str, delimiter: str) -> Decimal | None:
    """The number of a cell, or None if it is unreadable or ambiguous."""
    ambiguous = None
    if delimiter == ";":
        ambiguous = _AMBIGUOUS_POINT
    elif "," in text:  # only possible in a quoted cell
        ambiguous = _AMBIGUOUS_COMMA
    if ambiguous and (not _NUMBER.fullmatch(text) or ambiguous.fullmatch(text)):
        return None
    try:
        return Decimal(text.replace(",", "."))
    except InvalidOperation:
        return None


def _day(text: str) -> date:
    """``YYYY-MM-DD`` or ``DD.MM.YYYY``; raises ValueError."""
    if german := _GERMAN_DATE.fullmatch(text):
        day, month, year = map(int, german.groups())
        return date(year, month, day)
    return date.fromisoformat(text)


def _row(line: int, row: dict[str, str], delimiter: str) -> CsvRow:
    isin = row["isin"].upper()
    if not isin:
        raise OpeningCsvError(line, "isin")
    numbers: dict[str, Decimal] = {}
    for name in ("quantity", "avg_cost"):
        number = _number(row[name], delimiter)
        if number is None:
            raise OpeningCsvError(line, f"{name}_format")
        numbers[name] = number
    try:
        acquired = _day(row["acquired"]) if row.get("acquired") else None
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
    does not count (see :class:`Splits`).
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


@dataclass(frozen=True, slots=True)
class StoredSplit:
    """A stored valuation that is wrong for a split, and what it should have been."""

    instruments: tuple[str, ...]
    positions_cents: int  # the correct value of the positions


class SnapshotRow(Protocol):
    day: str
    positions_cents: int
    total_cents: int
    unpriced: int


class Splits:
    """Which splits the quantities of a day do not count.

    The one rule for every valuation on request. A close carried over such a split's
    ex-date must not be divided by its ratio. One instance reads each instrument's splits once.
    """

    def __init__(self, store: MarketStore, cfg: SimConfig) -> None:
        self.store, self.start = store, cfg.start_date
        self._ex_dates: dict[str, list[date]] = {}

    def ex_dates(self, instrument_id: str) -> list[date]:
        if instrument_id not in self._ex_dates:
            self._ex_dates[instrument_id] = [
                a.ex_date
                for a in effective_actions(self.store.corporate_actions(instrument_id, date.max))
                if a.kind is CorporateActionKind.SPLIT and a.value > 0
            ]
        return self._ex_dates[instrument_id]

    def uncounted(
        self, instrument_ids: Iterable[str], booked: Collection[SplitKey]
    ) -> set[SplitKey]:
        """The splits of ``instrument_ids`` that are not in ``booked``: booked later, or not
        booked yet. A split before the start date is never one of them: the quantity of a
        taken-over position already is per share as held then.

        Splits after the day are included; :func:`price_at` ignores them. Shares bought after
        an ex-date need no exception: a purchase needs a price of its day, so no close from
        before the split is carried to them.
        """
        return {
            (iid, ex)
            for iid in instrument_ids
            for ex in self.ex_dates(iid)
            if ex >= self.start and (iid, ex) not in booked
        }


def booked_splits(events: Iterable[LedgerEvent], day: date | None = None) -> set[SplitKey]:
    """The splits booked by ``events`` up to ``day`` (default: all of them)."""
    out: set[SplitKey] = set()
    for e in events:
        if not isinstance(e, Split) or (day is not None and e.event_time.date() > day):
            continue
        if ref := parse_ref(e.data_ref):
            out.add((e.instrument_id, ref[1]))
    return out


class StoredSplitCheck:
    """Finds stored valuations that v1.2.0 and older got wrong for a split on a closed day (#273).

    Those versions valued a tradable position at its unadjusted last close although the
    quantity already counted a later split. Nothing stored is changed; one instance per
    portfolio.
    """

    def __init__(self, store: MarketStore, cfg: SimConfig, max_staleness: int) -> None:
        self.store, self.cfg, self.max_staleness = store, cfg, max_staleness
        self.splits = Splits(store, cfg)

    def days(
        self,
        portfolio_id: str,
        allow_negative_cash: bool,
        events: Sequence[LedgerEvent],
        rows: Iterable[SnapshotRow],
    ) -> dict[date, StoredSplit]:
        """The affected days among the stored valuations ``rows`` (ascending by day).

        The quantities of each day come from a replay of ``events``. A day with unpriced
        positions has no value to correct and is left out.
        """
        state = LedgerState(portfolio_id, allow_negative_cash)
        booked: set[SplitKey] = set()
        applied = 0
        out: dict[date, StoredSplit] = {}
        for row in rows:
            day = date.fromisoformat(row.day)
            while applied < len(events) and events[applied].event_time.date() <= day:
                e = events[applied]
                applied += 1
                state.apply(e)
                booked |= booked_splits((e,))
            if not row.unpriced:
                found = self.affected(day, state.positions(), booked, row.positions_cents)
                if found:
                    out[day] = found
        return out

    def affected(
        self,
        day: date,
        positions: Mapping[str, Decimal],
        booked: Collection[SplitKey],
        stored_cents: int,
    ) -> StoredSplit | None:
        """What is wrong with the stored positions value of ``day``; ``None``: nothing found.

        ``positions``: the quantities of ``day``; ``booked``: the splits they count.
        The stored value has to equal the old valuation and differ from the current one,
        so a value that matches neither (market data changed since) is not reported.
        """
        locked = self.cfg.locked()  # those were split-adjusted by every version
        old: dict[str, Decimal] = {}
        for iid in positions:
            if iid in locked or not any(ex <= day for ex in self.splits.ex_dates(iid)):
                continue
            r = self.store.price_as_of(iid, day, self.max_staleness)
            if r.close is None or r.bar_date is None:
                continue
            if not any(r.bar_date < ex <= day for ex in self.splits.ex_dates(iid)):
                continue
            old[iid] = r.close
            start = self.cfg.start_date
            opening = any(p.instrument_id == iid for p in self.cfg.opening_positions)
            if opening and r.bar_date < start:  # v1.2.0 already counted the splits before start
                before = price_at(self.store, self.cfg, iid, day, self.max_staleness,
                                  share_day=start - timedelta(days=1)).close  # fmt: skip
                assert before is not None
                old[iid] = before
        if not old:
            return None
        unbooked = self.splits.uncounted(positions, booked)
        now_total = old_total = Decimal(0)
        wrong: list[str] = []
        for iid, qty in positions.items():
            close = price_at(
                self.store,
                self.cfg,
                iid,
                day,
                self.max_staleness,
                unbooked=() if iid in locked else unbooked,
            ).close
            if close is None:
                return None
            before = old.get(iid, close)
            now_total += round_cents(qty * close)
            old_total += round_cents(qty * before)
            if before != close:
                wrong.append(iid)
        stored = Decimal(stored_cents).scaleb(-2)
        if not stored == old_total != now_total:
            return None
        return StoredSplit(tuple(sorted(wrong)), int(now_total.scaleb(2)))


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
