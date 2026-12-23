"""Depot statements of a broker as the user exports them, for the reconciliation (#380).

Two formats, each one a versioned adapter; nothing is read from or sent to a broker:

* ``generic`` v1: ``isin,quantity,avg_cost[,acquired]`` as in ``docs/data-import.md`` (``,`` or
  ``;``, decimal point or comma, as a German Excel saves it).
* ``ing-depotuebersicht`` v1: the CSV "Depotübersicht" of the ING depot as its documented column
  layout reads: a few lines of header information (depot, ``Stand`` / ``Bewertungsdatum`` with the
  statement date), then a table separated by ``;`` with German numbers (``1.234,56``) and the
  columns ISIN, name, ``Stück/Nominal`` (units), ``Einstandskurs`` (average cost per unit) or
  ``Einstandswert`` (total cost), ``Währung``. The adapter finds the table by its header row and
  ignores every column it does not need. The tests use a synthetic file of that layout; a real
  export that differs is refused with the line and the reason, never read on a guess.

A file that is in no known format, or has one unreadable row, is refused as a whole.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from foliosimlab.core.money import round_cents
from foliosimlab.sim.opening import OpeningCsvError, parse_opening_csv

MAX_ROWS = 500
_ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", re.ASCII)
_DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})", re.ASCII)
_GERMAN = re.compile(r"[+-]?\d{1,3}(?:\.\d{3})*(?:,\d+)?|[+-]?\d+(?:,\d+)?", re.ASCII)
_STATEMENT_DATE = ("stand", "bewertung", "per ", "zum ")

QUANTITY = ("stück/nominal", "stück", "nominal", "bestand", "anzahl")
AVG_COST = (
    "einstandskurs",
    "ø einstandskurs",
    "durchschnittlicher einstandskurs",
    "einstandspreis",
)
TOTAL_COST = ("einstandswert", "anschaffungskosten", "einstandswert in eur")
CURRENCY = ("währung",)
NAME = ("name", "bezeichnung", "wertpapier", "wertpapierbezeichnung")


class DepotExportError(ValueError):
    """Refused file; the message is ``reconcile.import_invalid:<line>:<code>`` (nothing booked)."""

    def __init__(self, line: int, code: str) -> None:
        self.line, self.code = line, code
        super().__init__(f"reconcile.import_invalid:{line}:{code}")


@dataclass(frozen=True, slots=True)
class ExportPosition:
    isin: str
    quantity: Decimal
    avg_cost: Decimal  # per unit, EUR, fees included
    total_cost: Decimal  # cent-exact: the broker's figure, else units x average
    name: str | None = None
    line: int = 0


@dataclass(frozen=True, slots=True)
class DepotExport:
    format: str
    version: int
    as_of: date | None  # the statement date, if the file carries one
    positions: tuple[ExportPosition, ...]


def parse_depot_export(content: str) -> DepotExport:
    """Detect the format and read it; raises :class:`DepotExportError`."""
    content = content.removeprefix("\ufeff")
    if not content.strip():
        raise DepotExportError(1, "empty")
    cells = _rows(content)
    for _, row in cells:
        names = {c.strip().lower() for c in row}
        if {"isin", "quantity", "avg_cost"} <= names:
            return _generic(content)
        if "isin" in names and names & set(QUANTITY):
            return _ing(cells)
    raise DepotExportError(1, "format_unknown")


def _rows(content: str) -> list[tuple[int, list[str]]]:
    first = next((ln for ln in content.splitlines() if ln.strip(' \t,;"')), "")
    delimiter = ";" if ";" in first or content.count(";") > content.count(",") else ","
    reader = csv.reader(io.StringIO(content, newline=""), delimiter=delimiter)
    out: list[tuple[int, list[str]]] = []
    try:
        for row in reader:
            out.append((reader.line_num, row))
    except csv.Error:
        raise DepotExportError(reader.line_num, "columns") from None
    return out


def _generic(content: str) -> DepotExport:
    try:
        rows = parse_opening_csv(content)
    except OpeningCsvError as exc:
        _, line, code = str(exc).split(":")
        raise DepotExportError(int(line), code) from None
    isins = [r.isin for r in rows]
    if len(set(isins)) != len(isins):
        raise DepotExportError(1, "isin_duplicate")
    return DepotExport(
        "generic", 1, None,
        tuple(
            ExportPosition(r.isin, r.quantity, r.avg_cost, round_cents(r.quantity * r.avg_cost),
                           None, i + 2)
            for i, r in enumerate(rows)
        ),
    )  # fmt: skip


def _german(text: str) -> Decimal | None:
    text = text.strip()
    if not _GERMAN.fullmatch(text):
        return None
    try:
        return Decimal(text.replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def _ing(rows: list[tuple[int, list[str]]]) -> DepotExport:
    head = next(i for i, (_, r) in enumerate(rows) if "isin" in {c.strip().lower() for c in r})
    header_line, header = rows[head]
    index = {c.strip().lower(): i for i, c in enumerate(header) if c.strip()}

    def column(aliases: tuple[str, ...]) -> int | None:
        return next((index[a] for a in aliases if a in index), None)

    isin_at, qty_at = index["isin"], column(QUANTITY)
    avg_at, total_at = column(AVG_COST), column(TOTAL_COST)
    ccy_at, name_at = column(CURRENCY), column(NAME)
    if qty_at is None:
        raise DepotExportError(header_line, "header")
    if avg_at is None and total_at is None:
        raise DepotExportError(header_line, "cost_column")
    as_of = _statement_date(rows[:head])
    out: list[ExportPosition] = []
    for line, row in rows[head + 1 :]:
        cells = [c.strip() for c in row]
        if not any(cells):
            if out:
                break  # the table ends at the first empty line
            continue
        isin = (cells[isin_at] if isin_at < len(cells) else "").upper()
        if not isin and out:
            break  # a total line below the table
        if len(cells) < len(header) - 1:
            raise DepotExportError(line, "columns")
        if not _ISIN.fullmatch(isin):
            raise DepotExportError(line, "isin")
        quantity = _german(cells[qty_at])
        if quantity is None or quantity <= 0:
            raise DepotExportError(line, "quantity")
        if ccy_at is not None and cells[ccy_at].upper() not in ("EUR", ""):
            raise DepotExportError(line, "currency")
        avg = _german(cells[avg_at]) if avg_at is not None else None
        total = _german(cells[total_at]) if total_at is not None else None
        if avg is None and total is None:
            raise DepotExportError(line, "avg_cost")
        if avg is None:
            assert total is not None
            avg = total / quantity
        if avg <= 0 or (total is not None and total <= 0):
            raise DepotExportError(line, "avg_cost")
        out.append(
            ExportPosition(
                isin, quantity, avg, round_cents(total) if total is not None
                else round_cents(quantity * avg),
                cells[name_at] if name_at is not None and name_at < len(cells) else None, line,
            )
        )  # fmt: skip
        if len(out) > MAX_ROWS:
            raise DepotExportError(line, "too_many_rows")
    if not out:
        raise DepotExportError(header_line, "empty")
    isins = [p.isin for p in out]
    if len(set(isins)) != len(isins):
        raise DepotExportError(header_line, "isin_duplicate")
    return DepotExport("ing-depotuebersicht", 1, as_of, tuple(out))


def _statement_date(preamble: list[tuple[int, list[str]]]) -> date | None:
    for _, row in preamble:
        text = " ".join(row).lower()
        if any(k in text for k in _STATEMENT_DATE) and (m := _DATE.search(text)):
            day, month, year = map(int, m.groups())
            try:
                return date(year, month, day)
            except ValueError:
                return None
    return None
