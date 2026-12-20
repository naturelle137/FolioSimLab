"""CSV import adapter for user-supplied data. Format: ``docs/data-import.md``."""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from foliosimlab.data.ports import (
    Bar,
    CorporateAction,
    CorporateActionKind,
    InstrumentRef,
    ProviderCapabilities,
    ProviderError,
)
from foliosimlab.data.store import check_scale

PROVIDER_ID = "csv"

# Columns in which an unquoted decimal comma cuts off a value (volume is a whole number anyway).
_DECIMAL_COLUMNS = {"close", "adj_factor", "value", "cost_share", "cash_per_share",
                    "fraction_price"}  # fmt: skip

CAPABILITIES = ProviderCapabilities(
    provider_id=PROVIDER_ID,
    has_delisted=True,  # whatever the user supplies
    has_corporate_actions=True,
    has_publication_timestamp=False,
    redistribution_allowed=False,  # user data: licence unknown, never redistribute
    licence_id="user-supplied",
    rate_limit_per_minute=None,
)


def _decimal(raw: str, file: Path, line: int, column: str) -> Decimal:
    try:
        value = Decimal(raw.strip())
        if not value.is_finite():
            raise InvalidOperation
        return check_scale(value)
    except (InvalidOperation, ValueError) as exc:
        raise ProviderError("data.csv.bad_number", f"{file.name}:{line} {column}={raw!r}") from exc


def _day(raw: str, file: Path, line: int) -> date:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ProviderError("data.csv.bad_date", f"{file.name}:{line} {raw!r}") from exc


def _whole(cell: str) -> bool:
    return cell.strip().lstrip("+-").isdecimal()


def _check_cells(names: list[str], cells: list[str], file: Path, line: int) -> None:
    """Refuse a row that shows an unquoted decimal comma, which shifts all following cells."""
    # Columns up to the last named one; a value beyond it has no meaning.
    width = max((n for n, name in enumerate(names, 1) if name.strip()), default=0)
    if any(cell.strip() for cell in cells[width:]):
        raise ProviderError("data.csv.surplus_cells", f"{file.name}:{line}")
    if len(cells) <= len(names):
        return
    # An empty surplus cell hides the shift: "100,5" then reads as 100 followed by 5.
    for n, name in enumerate(names[: width - 1]):
        if name in _DECIMAL_COLUMNS and _whole(cells[n]) and cells[n + 1].strip().isdecimal():
            raise ProviderError("data.csv.surplus_cells", f"{file.name}:{line} {name}")


def _rows(path: Path, required: set[str]) -> list[tuple[int, dict[str, str]]]:
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.reader(fh)
            names = next(reader, [])
            missing = required - set(names)
            if missing:
                raise ProviderError("data.csv.missing_column", f"{path.name}: {sorted(missing)}")
            out: list[tuple[int, dict[str, str]]] = []
            for cells in reader:
                if not cells:
                    continue
                _check_cells(names, cells, path, reader.line_num)
                padded = cells + [""] * (len(names) - len(cells))
                out.append((reader.line_num, dict(zip(names, padded, strict=False))))
            return out
    except OSError as exc:
        raise ProviderError("data.csv.unreadable", f"{path.name}: {exc.strerror}") from exc


class CsvProvider:
    """Serves one instrument from a bars CSV and an optional corporate-actions CSV.

    Bars:    ``date,close[,adj_factor][,volume]`` (ISO dates, ``.`` decimal point).
    Actions: ``date,kind,value[,child_instrument,cost_share]`` with kind ``dividend``,
    ``split``, ``spin_off`` (needs both extra columns), ``delisting``, ``cash_merger`` or
    ``stock_merger`` (needs ``child_instrument`` = new instrument; optional ``cash_per_share``,
    ``fraction_price``).
    Missing optional values stay empty (None); nothing is filled in.
    """

    def __init__(
        self,
        instrument: InstrumentRef,
        bars_csv: Path,
        actions_csv: Path | None = None,
    ) -> None:
        self.instrument = instrument
        self.bars_csv = bars_csv
        self.actions_csv = actions_csv

    def capabilities(self) -> ProviderCapabilities:
        return CAPABILITIES

    def instruments(self) -> list[InstrumentRef]:
        return [self.instrument]

    def bars(self, instrument_id: str, start: date, end: date) -> list[Bar]:
        if instrument_id != self.instrument.instrument_id:
            return []
        out: list[Bar] = []
        for line, row in _rows(self.bars_csv, {"date", "close"}):
            day = _day(row["date"], self.bars_csv, line)
            if not start <= day <= end:
                continue
            adj = (row.get("adj_factor") or "").strip()
            vol = (row.get("volume") or "").strip()
            out.append(
                Bar(
                    instrument_id,
                    day,
                    _decimal(row["close"], self.bars_csv, line, "close"),
                    _decimal(adj, self.bars_csv, line, "adj_factor") if adj else None,
                    _decimal(vol, self.bars_csv, line, "volume") if vol else None,
                    PROVIDER_ID,
                    f"{self.bars_csv.name}:{line}",
                )
            )
        return out

    def corporate_actions(
        self, instrument_id: str, start: date, end: date
    ) -> list[CorporateAction]:
        if self.actions_csv is None or instrument_id != self.instrument.instrument_id:
            return []
        out: list[CorporateAction] = []
        for line, row in _rows(self.actions_csv, {"date", "kind", "value"}):
            day = _day(row["date"], self.actions_csv, line)
            if not start <= day <= end:
                continue
            try:
                kind = CorporateActionKind(row["kind"].strip().lower())
            except ValueError as exc:
                raise ProviderError(
                    "data.csv.bad_kind", f"{self.actions_csv.name}:{line} {row['kind']!r}"
                ) from exc
            value = _decimal(row["value"], self.actions_csv, line, "value")
            child = (row.get("child_instrument") or "").strip() or None
            share_raw = (row.get("cost_share") or "").strip()
            share = _decimal(share_raw, self.actions_csv, line, "cost_share") if share_raw else None
            if kind is CorporateActionKind.SPIN_OFF and (
                child is None or share is None or not 0 <= share <= 1
            ):
                raise ProviderError(
                    "data.csv.bad_spin_off",
                    f"{self.actions_csv.name}:{line} needs child_instrument and 0<=cost_share<=1",
                )
            cash_raw = (row.get("cash_per_share") or "").strip()
            cash = (
                _decimal(cash_raw, self.actions_csv, line, "cash_per_share") if cash_raw else None
            )
            frac_raw = (row.get("fraction_price") or "").strip()
            frac = (
                _decimal(frac_raw, self.actions_csv, line, "fraction_price") if frac_raw else None
            )
            if kind is CorporateActionKind.STOCK_MERGER and (
                child is None or value <= 0 or (cash or 0) < 0 or (frac or 0) < 0
            ):
                raise ProviderError(
                    "data.csv.bad_stock_merger",
                    f"{self.actions_csv.name}:{line} needs child_instrument, value>0 "
                    "and non-negative cash_per_share/fraction_price",
                )
            if kind is CorporateActionKind.DELISTING and value < 0:
                raise ProviderError(
                    "data.csv.bad_number", f"{self.actions_csv.name}:{line} value={row['value']!r}"
                )
            out.append(
                CorporateAction(
                    instrument_id,
                    day,
                    kind,
                    value,
                    PROVIDER_ID,
                    f"{self.actions_csv.name}:{line}",
                    child,
                    share,
                    cash,
                    frac,
                )  # fmt: skip
            )
        return out
