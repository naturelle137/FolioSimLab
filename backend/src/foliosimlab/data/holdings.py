"""User-imported ETF/fund holdings (provider CSV) as immutable, point-in-time versions.

Nothing is bundled or scraped: constituents, sectors and countries exist only if the user
imported a file. Every import stores its ``as_of`` date, a source label and the file hash; a
changed file for the same date becomes a new version, an identical file is a no-op. A version is
selected for a date ``d`` by the latest ``as_of <= d`` (ties: the newest import).

CSV format: see ``docs/data-import.md``. Weights are percentages with ``.`` as decimal point.
A row that shows an unquoted decimal comma is refused, never read with the cut-off weight.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import Engine, text

# field -> accepted header names (lower case); override per file with ``mapping``.
DEFAULT_COLUMNS: dict[str, tuple[str, ...]] = {
    "isin": ("isin", "constituent_isin"),
    "name": ("name", "constituent", "holding", "security"),
    "weight": ("weight", "weight %", "weight (%)", "weight_percent", "% of net assets"),
    "currency": ("currency", "ccy"),
    "sector": ("sector",),
    "country": ("country", "location"),
}
MAX_TOTAL_PERCENT = Decimal("100.5")


class HoldingsError(ValueError):
    """Import problem; the message is user-facing and nothing is stored."""


@dataclass(frozen=True)
class Constituent:
    isin: str | None
    name: str | None
    weight: Decimal  # fraction of the fund value (0.05 = 5 %)
    currency: str | None = None
    sector: str | None = None
    country: str | None = None

    @property
    def key(self) -> str:
        return self.isin or self.name or ""


@dataclass(frozen=True)
class HoldingsVersion:
    id: int
    instrument_id: str
    as_of: date
    source: str
    constituents: tuple[Constituent, ...]


def parse_holdings(
    path: Path, mapping: dict[str, str] | None = None, delimiter: str = ","
) -> list[Constituent]:
    """Parse and validate a holdings CSV; any bad row rejects the whole file."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter)
        names = next(reader, [])
        headers = {h.strip().lower(): h for h in names if h}
        # Columns up to the last named one; any cell beyond it has no meaning.
        width = max((n for n, h in enumerate(names, 1) if h.strip()), default=0)
        column: dict[str, str | None] = {}
        for field, aliases in DEFAULT_COLUMNS.items():
            wanted = (mapping or {}).get(field)
            if wanted is not None:
                column[field] = headers.get(wanted.strip().lower())
                if column[field] is None:
                    raise HoldingsError(f"mapped column for {field!r} not found: {wanted!r}")
            else:
                column[field] = next((headers[a] for a in aliases if a in headers), None)
        if column["weight"] is None or (column["isin"] is None and column["name"] is None):
            raise HoldingsError("holdings file needs a weight column and an ISIN or name column")

        def cell(row: dict[str, str], field: str) -> str | None:
            col = column[field]
            return (row.get(col) or "").strip() or None if col else None

        # The column right of the weight receives the decimals of an unquoted "4,5".
        after_weight: str | None = None
        position = max(n for n, h in enumerate(names) if h == column["weight"]) + 1
        if position < width:
            after_weight = next((k for k, v in column.items() if v == names[position]), None)

        out: list[Constituent] = []
        seen: set[str] = set()
        for cells in reader:
            if not cells:
                continue
            line = reader.line_num
            if any(value.strip() for value in cells[width:]):
                raise HoldingsError(f"line {line}: more cells than the header has columns")
            row = dict(zip(names, cells, strict=False))
            # An empty surplus cell hides the shift: digits where text belongs reveal it.
            # A numeric sector or country code alone is legitimate, a numeric currency never.
            shifted = after_weight == "currency" or len(cells) > width
            if after_weight and shifted and (cell(row, after_weight) or "").isdecimal():
                raise HoldingsError(
                    f"line {line}: number in the {after_weight} column (unquoted decimal comma?)"
                )
            raw = (cell(row, "weight") or "").rstrip("%").strip()
            try:
                weight = Decimal(raw)
            except InvalidOperation:
                raise HoldingsError(f"line {line}: invalid weight {raw!r}") from None
            if not weight.is_finite() or weight < 0 or weight > 100:
                raise HoldingsError(f"line {line}: weight {raw!r} outside 0..100 %")
            c = Constituent(
                cell(row, "isin"),
                cell(row, "name"),
                weight / 100,
                (cell(row, "currency") or "").upper() or None,
                cell(row, "sector"),
                (cell(row, "country") or "").upper() or None,
            )
            if not c.key:
                raise HoldingsError(f"line {line}: constituent has neither ISIN nor name")
            if c.key in seen:
                raise HoldingsError(f"line {line}: duplicate constituent {c.key!r}")
            seen.add(c.key)
            out.append(c)
    if not out:
        raise HoldingsError("holdings file has no rows")
    if sum((c.weight for c in out), Decimal(0)) * 100 > MAX_TOTAL_PERCENT:
        raise HoldingsError("weights sum to more than 100.5 %")
    return out


class HoldingsStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def import_file(
        self,
        isin: str,
        path: Path,
        as_of: date,
        source: str,
        mapping: dict[str, str] | None = None,
        delimiter: str = ",",
    ) -> tuple[int, int, bool]:
        """Store a holdings version; returns ``(version_id, rows, created)``."""
        rows = parse_holdings(path, mapping, delimiter)
        # Hash the parsed rows, not the file: a corrected column mapping of the same
        # file yields different rows and must create a new version.
        digest = hashlib.sha256(repr([(r, str(r.weight)) for r in rows]).encode()).hexdigest()
        with self.engine.begin() as c:
            fund = c.execute(text("SELECT id FROM instrument WHERE isin=:i"), {"i": isin}).scalar()
            if fund is None:
                raise HoldingsError(f"no portfolio instrument with ISIN {isin}")
            existing = c.execute(
                text(
                    "SELECT id FROM fund_holdings_version "
                    "WHERE instrument_id=:f AND as_of=:d AND file_sha256=:h"
                ),
                {"f": fund, "d": as_of.isoformat(), "h": digest},
            ).scalar()
            if existing is not None:
                return existing, len(rows), False
            version = c.execute(
                text(
                    "INSERT INTO fund_holdings_version (instrument_id, as_of, source, "
                    "file_sha256, imported_at, row_count) VALUES (:f, :d, :s, :h, :t, :n)"
                ),
                {
                    "f": fund,
                    "d": as_of.isoformat(),
                    "s": source,
                    "h": digest,
                    "t": datetime.now(UTC).isoformat(),
                    "n": len(rows),
                },
            ).lastrowid
            for n, r in enumerate(rows, 1):
                c.execute(
                    text("INSERT INTO fund_holding VALUES (:v, :n, :i, :nm, :w, :c, :s, :k)"),
                    {
                        "v": version,
                        "n": n,
                        "i": r.isin,
                        "nm": r.name,
                        "w": str(r.weight * 100),
                        "c": r.currency,
                        "s": r.sector,
                        "k": r.country,
                    },
                )
        return version, len(rows), True

    def as_of(self, instrument_id: str, day: date) -> HoldingsVersion | None:
        """Newest version with ``as_of <= day``; ``None`` if the fund has none yet."""
        with self.engine.connect() as c:
            head = c.execute(
                text(
                    "SELECT id, as_of, source FROM fund_holdings_version "
                    "WHERE instrument_id=:f AND as_of<=:d ORDER BY as_of DESC, id DESC LIMIT 1"
                ),
                {"f": instrument_id, "d": day.isoformat()},
            ).first()
            if head is None:
                return None
            rows = c.execute(
                text(
                    "SELECT constituent_isin, name, weight_percent, currency, sector, country "
                    "FROM fund_holding WHERE version_id=:v ORDER BY line"
                ),
                {"v": head.id},
            ).all()
        return HoldingsVersion(
            head.id,
            instrument_id,
            date.fromisoformat(head.as_of),
            head.source,
            tuple(Constituent(r[0], r[1], Decimal(r[2]) / 100, r[3], r[4], r[5]) for r in rows),
        )
