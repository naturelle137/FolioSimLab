"""Parquet cache (daily bars, corporate actions) queried through DuckDB.

Layout under ``<data_dir>/market/``: ``bars/<provider>__<instrument>.parquet``
and ``actions/<provider>__<instrument>.parquet``. Every row carries provider,
fetched_at and source_ref. Prices are ``decimal128(20, 8)``; floats never occur.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind, FxRate

DEC = pa.decimal128(20, 8)
DEC_SCALE = 8

BAR_SCHEMA = pa.schema(
    [
        ("instrument_id", pa.string()),
        ("day", pa.date32()),
        ("close", DEC),
        ("adj_factor", DEC),
        ("volume", DEC),
        ("provider", pa.string()),
        ("fetched_at", pa.timestamp("us", tz="UTC")),
        ("source_ref", pa.string()),
    ]
)
ACTION_SCHEMA = pa.schema(
    [
        ("instrument_id", pa.string()),
        ("ex_date", pa.date32()),
        ("kind", pa.string()),
        ("value", DEC),
        ("provider", pa.string()),
        ("fetched_at", pa.timestamp("us", tz="UTC")),
        ("source_ref", pa.string()),
        ("child_instrument_id", pa.string()),
        ("cost_share", DEC),
        ("cash_per_share", DEC),
        ("fraction_price", DEC),
    ]
)

FX_SCHEMA = pa.schema(
    [
        ("base", pa.string()),
        ("quote", pa.string()),
        ("day", pa.date32()),
        ("rate", DEC),
        ("provider", pa.string()),
        ("fetched_at", pa.timestamp("us", tz="UTC")),
        ("source_ref", pa.string()),
    ]
)

MANUAL = "manual"  # provider id of prices the user typed in
# provider id of EUR closes derived from a foreign home listing and ECB rates (#343)
DERIVED = "yahoo-derived"

_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def check_scale(value: Decimal) -> Decimal:
    """Reject values needing more than 8 decimals instead of rounding silently."""
    exp = value.as_tuple().exponent
    if isinstance(exp, int) and exp < -DEC_SCALE:
        raise ValueError(f"more than {DEC_SCALE} decimals: {value}")
    return value


class AsOfStatus(StrEnum):
    OK = "ok"  # bar on the requested day
    STALE = "stale"  # latest earlier bar, older than the requested day
    MISSING = "missing"  # nothing on/before the day, or older than max staleness


@dataclass(frozen=True)
class AsOfResult:
    status: AsOfStatus
    requested: date
    bar_date: date | None = None
    close: Decimal | None = None
    adj_factor: Decimal | None = None
    staleness_days: int | None = None
    provider: str | None = None


class MarketStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.root = data_dir / "market"
        self.bars_dir = self.root / "bars"
        self.actions_dir = self.root / "actions"
        self.fx_dir = self.root / "fx"

    def _file(self, base: Path, provider: str, instrument_id: str) -> Path:
        return base / f"{_SAFE.sub('_', provider)}__{_SAFE.sub('_', instrument_id)}.parquet"

    def _read(self, sql: str, params: list[object]) -> list[tuple[object, ...]]:
        with duckdb.connect(":memory:") as con:
            return con.execute(sql, params).fetchall()

    # -- writes -------------------------------------------------------------
    def write_bars(self, bars: Sequence[Bar], fetched_at: datetime) -> int:
        """Upsert by (provider, instrument, day); later fetches replace earlier rows."""
        if fetched_at.tzinfo is None:
            raise ValueError("fetched_at must be timezone-aware")
        groups: dict[tuple[str, str], list[Bar]] = {}
        for b in bars:
            groups.setdefault((b.provider, b.instrument_id), []).append(b)
        self.bars_dir.mkdir(parents=True, exist_ok=True)
        for (provider, instrument), rows in groups.items():
            path = self._file(self.bars_dir, provider, instrument)
            merged: dict[date, dict[str, Any]] = {r["day"]: r for r in self._existing(path)}
            for b in rows:
                merged[b.day] = {
                    "instrument_id": instrument,
                    "day": b.day,
                    "close": check_scale(b.close),
                    "adj_factor": None if b.adj_factor is None else check_scale(b.adj_factor),
                    "volume": None if b.volume is None else check_scale(b.volume),
                    "provider": provider,
                    "fetched_at": fetched_at.astimezone(UTC),
                    "source_ref": b.source_ref,
                }
            ordered = [merged[d] for d in sorted(merged)]
            pq.write_table(pa.Table.from_pylist(ordered, schema=BAR_SCHEMA), path)
        return len(bars)

    def delete_bar(self, provider: str, instrument_id: str, day: date) -> None:
        path = self._file(self.bars_dir, provider, instrument_id)
        rows = self._existing(path)
        kept = [r for r in rows if r["day"] != day]
        if not kept:
            path.unlink(missing_ok=True)
        elif len(kept) < len(rows):
            pq.write_table(pa.Table.from_pylist(kept, schema=BAR_SCHEMA), path)

    def write_actions(self, actions: Sequence[CorporateAction], fetched_at: datetime) -> int:
        if fetched_at.tzinfo is None:
            raise ValueError("fetched_at must be timezone-aware")
        groups: dict[tuple[str, str], list[CorporateAction]] = {}
        for a in actions:
            groups.setdefault((a.provider, a.instrument_id), []).append(a)
        self.actions_dir.mkdir(parents=True, exist_ok=True)
        for (provider, instrument), rows in groups.items():
            path = self._file(self.actions_dir, provider, instrument)
            merged: dict[tuple[date, str], dict[str, Any]] = {
                (r["ex_date"], r["kind"]): r for r in self._existing(path)
            }
            for a in rows:
                merged[(a.ex_date, a.kind.value)] = {
                    "instrument_id": instrument,
                    "ex_date": a.ex_date,
                    "kind": a.kind.value,
                    "value": check_scale(a.value),
                    "provider": provider,
                    "fetched_at": fetched_at.astimezone(UTC),
                    "source_ref": a.source_ref,
                    "child_instrument_id": a.child_instrument_id,
                    "cost_share": None if a.cost_share is None else check_scale(a.cost_share),
                    "cash_per_share": None
                    if a.cash_per_share is None
                    else check_scale(a.cash_per_share),
                    "fraction_price": None
                    if a.fraction_price is None
                    else check_scale(a.fraction_price),
                }
            ordered = [merged[k] for k in sorted(merged, key=lambda k: (k[0], k[1]))]
            pq.write_table(pa.Table.from_pylist(ordered, schema=ACTION_SCHEMA), path)
        return len(actions)

    def write_fx(self, rates: Sequence[FxRate], fetched_at: datetime) -> int:
        """Upsert by (provider, base, quote, day)."""
        if fetched_at.tzinfo is None:
            raise ValueError("fetched_at must be timezone-aware")
        groups: dict[tuple[str, str, str], list[FxRate]] = {}
        for r in rates:
            groups.setdefault((r.provider, r.base, r.quote), []).append(r)
        self.fx_dir.mkdir(parents=True, exist_ok=True)
        for (provider, base, quote), rows in groups.items():
            path = self._file(self.fx_dir, provider, f"{base}{quote}")
            merged: dict[date, dict[str, Any]] = {r["day"]: r for r in self._existing(path)}
            for r in rows:
                merged[r.day] = {
                    "base": base,
                    "quote": quote,
                    "day": r.day,
                    "rate": check_scale(r.rate),
                    "provider": provider,
                    "fetched_at": fetched_at.astimezone(UTC),
                    "source_ref": r.source_ref,
                }
            ordered = [merged[d] for d in sorted(merged)]
            pq.write_table(pa.Table.from_pylist(ordered, schema=FX_SCHEMA), path)
        return len(rates)

    @staticmethod
    def _existing(path: Path) -> list[dict[str, Any]]:
        return pq.read_table(path).to_pylist() if path.is_file() else []

    def set_adj_factors(
        self, provider: str, instrument_id: str, factors: Mapping[date, Decimal]
    ) -> None:
        """Replace only ``adj_factor`` of stored bars; every other column (raw close,
        ``fetched_at``, ...) stays, so valuations do not change."""
        path = self._file(self.bars_dir, provider, instrument_id)
        rows = self._existing(path)
        for r in rows:
            if r["instrument_id"] == instrument_id and r["day"] in factors:
                r["adj_factor"] = check_scale(factors[r["day"]])
        tmp = path.with_name(path.name + ".tmp")  # not matched by the ``*.parquet`` glob
        pq.write_table(pa.Table.from_pylist(rows, schema=BAR_SCHEMA), tmp)
        tmp.replace(path)

    def fetch_days(self, provider: str, instrument_id: str) -> dict[date, date]:
        """Bar day -> UTC date on which that row was last fetched."""
        path = self._file(self.bars_dir, provider, instrument_id)
        return {r["day"]: r["fetched_at"].astimezone(UTC).date() for r in self._existing(path)}

    def _adjustment_file(self, provider: str, instrument_id: str, suffix: str) -> Path:
        path = self._file(self.root / "adjustments", provider, instrument_id)
        return path.with_name(path.name.removesuffix(".parquet") + suffix)

    @staticmethod
    def _read_day(path: Path) -> date | None:
        return date.fromisoformat(path.read_text("ascii").strip()) if path.is_file() else None

    @staticmethod
    def _write_day(path: Path, day: date) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(day.isoformat(), "ascii")

    def factors_synced(self, provider: str, instrument_id: str) -> date | None:
        """Date of the last full refetch of the adjustment factors, if there was one."""
        return self._read_day(self._adjustment_file(provider, instrument_id, ".txt"))

    def mark_factors_synced(self, provider: str, instrument_id: str, day: date) -> None:
        self._write_day(self._adjustment_file(provider, instrument_id, ".txt"), day)

    def history_start(self, provider: str, instrument_id: str) -> date | None:
        """First day of the last full refetch that began later than the stored bars."""
        return self._read_day(self._adjustment_file(provider, instrument_id, ".start"))

    def set_history_start(self, provider: str, instrument_id: str, day: date) -> None:
        self._write_day(self._adjustment_file(provider, instrument_id, ".start"), day)

    # -- listing changes ----------------------------------------------------
    def foreign_listing(self, instrument_id: str, ticker: str) -> bool:
        """Whether cached Yahoo bars of the instrument come from another ticker."""
        path = self._file(self.bars_dir, "yahoo", instrument_id)
        prefix = f"yahoo:{ticker}:"
        return any(not str(r["source_ref"]).startswith(prefix) for r in self._existing(path))

    def retire(self, instrument_id: str, providers: Sequence[str] | None = None) -> None:
        """Move an instrument's cached bars and actions (of ``providers``; None: all) aside.

        Used when its listing changes: prices of another listing or currency must never be
        continued. Nothing is deleted; the files end up in ``market/retired/<time>/``.
        """
        target = self.root / "retired" / f"{datetime.now(UTC):%Y%m%dT%H%M%S%f}"
        name = _SAFE.sub("_", instrument_id)
        for base in (self.bars_dir, self.actions_dir, self.root / "adjustments"):
            for path in sorted(base.glob(f"*__{name}.*")):
                provider, rest = path.name.split("__", 1)
                if rest.rsplit(".", 1)[0] != name:
                    continue
                if providers is not None and provider not in providers:
                    continue
                dest = target / base.name
                dest.mkdir(parents=True, exist_ok=True)
                path.replace(dest / path.name)

    # -- reads --------------------------------------------------------------
    def bar_dates(self, instrument_id: str) -> list[date]:
        """Distinct bar dates over all providers, ascending."""
        if not any(self.bars_dir.glob("*.parquet")):
            return []
        rows = self._read(
            "select distinct day from read_parquet(?) where instrument_id = ? order by day",
            [self._glob(self.bars_dir), instrument_id],
        )
        return [r[0] for r in rows]  # type: ignore[misc]

    def last_fetch(self, instrument_id: str) -> datetime | None:
        """When a provider (not the user) last delivered a bar of the instrument."""
        if not any(self.bars_dir.glob("*.parquet")):
            return None
        rows = self._read(
            "select max(fetched_at) from read_parquet(?) where instrument_id = ? and provider <> ?",
            [self._glob(self.bars_dir), instrument_id, MANUAL],
        )
        value = rows[0][0] if rows else None
        if not isinstance(value, datetime):
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value

    def bars(self, instrument_id: str, provider: str | None = None) -> list[Bar]:
        if not any(self.bars_dir.glob("*.parquet")):
            return []
        rows = self._read(
            "select day, close, adj_factor, volume, provider, source_ref "
            "from read_parquet(?) where instrument_id = ? and (? is null or provider = ?) "
            "order by day, provider",
            [self._glob(self.bars_dir), instrument_id, provider, provider],
        )
        return [Bar(instrument_id, *r) for r in rows]  # type: ignore[arg-type]

    def fx_rates(self, base: str, quote: str) -> list[FxRate]:
        if not any(self.fx_dir.glob("*.parquet")):
            return []
        rows = self._read(
            "select day, rate, provider, source_ref from read_parquet(?) "
            "where base = ? and quote = ? order by day, provider",
            [self._glob(self.fx_dir), base, quote],
        )
        return [FxRate(base, quote, *r) for r in rows]  # type: ignore[arg-type]

    def corporate_actions(self, instrument_id: str, as_of: date) -> list[CorporateAction]:
        if not any(self.actions_dir.glob("*.parquet")):
            return []
        rows = self._read(
            "select ex_date, kind, value, provider, source_ref, child_instrument_id, cost_share, "
            "cash_per_share, fraction_price "
            "from read_parquet(?, union_by_name = true) "
            "where instrument_id = ? and ex_date <= ? order by ex_date, kind, provider",
            [self._glob(self.actions_dir), instrument_id, as_of],
        )
        return [
            CorporateAction(instrument_id, d, CorporateActionKind(k), v, p, s, c, cs, cp, fp)  # type: ignore[arg-type]
            for d, k, v, p, s, c, cs, cp, fp in rows
        ]

    def cached(self) -> CachedMarketStore:
        """Read view for one request or simulation run (see :class:`CachedMarketStore`)."""
        return CachedMarketStore(self.data_dir)

    def price_as_of(
        self,
        instrument_id: str,
        day: date,
        max_staleness_days: int = 5,
        provider: str | None = None,
    ) -> AsOfResult:
        """Latest bar on/before ``day``. Never interpolated, never looked ahead.

        A bar older than ``max_staleness_days`` calendar days counts as missing.
        Several providers on the same date: the most recently fetched wins; equal fetch
        times: the last provider id.
        """
        if not any(self.bars_dir.glob("*.parquet")):
            return AsOfResult(AsOfStatus.MISSING, day)
        rows = self._read(
            "select day, close, adj_factor, provider from read_parquet(?) "
            "where instrument_id = ? and day <= ? and (? is null or provider = ?) "
            "order by day desc, fetched_at desc, provider desc limit 1",
            [self._glob(self.bars_dir), instrument_id, day, provider, provider],
        )
        return _as_of(day, rows[0] if rows else None, max_staleness_days)

    @staticmethod
    def _glob(directory: Path) -> str:
        return (directory / "*.parquet").as_posix()


def _as_of(day: date, row: tuple[Any, ...] | None, max_staleness_days: int) -> AsOfResult:
    """``row``: (bar day, close, adj_factor, provider) of the latest bar on/before ``day``."""
    if row is None:
        return AsOfResult(AsOfStatus.MISSING, day)
    bar_day, close, adj, prov = row
    age = (day - bar_day).days
    if age > max_staleness_days:
        return AsOfResult(AsOfStatus.MISSING, day, staleness_days=age)
    status = AsOfStatus.OK if age == 0 else AsOfStatus.STALE
    return AsOfResult(status, day, bar_day, close, adj, age, prov)


class CachedMarketStore(MarketStore):
    """Reads each instrument's bars and actions once and answers later queries from memory.

    Create one per request or simulation run and drop it afterwards: it does not see data
    written after an instrument's first read, so it must not outlive the run.
    """

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir)
        # per instrument: (bar, fetched_at in microseconds), ordered by (day, provider)
        self._rows: dict[str, list[tuple[Bar, int]]] = {}
        # per (instrument, provider filter): ascending days and the winning row of each
        self._daily: dict[tuple[str, str | None], tuple[list[date], list[tuple[Any, ...]]]] = {}
        self._actions: dict[str, list[CorporateAction]] = {}

    def _series(self, instrument_id: str) -> list[tuple[Bar, int]]:
        if instrument_id not in self._rows:
            rows: list[tuple[Any, ...]] = []
            if any(self.bars_dir.glob("*.parquet")):
                rows = self._read(
                    "select day, close, adj_factor, volume, provider, source_ref, "
                    "epoch_us(fetched_at) from read_parquet(?) where instrument_id = ? "
                    "order by day, provider",
                    [self._glob(self.bars_dir), instrument_id],
                )
            self._rows[instrument_id] = [(Bar(instrument_id, *r[:6]), r[6]) for r in rows]
        return self._rows[instrument_id]

    def read_instruments(self) -> set[str]:
        """Instruments whose bars this view has read."""
        return set(self._rows)

    def bar_dates(self, instrument_id: str) -> list[date]:
        return list(dict.fromkeys(b.day for b, _ in self._series(instrument_id)))

    def bars(self, instrument_id: str, provider: str | None = None) -> list[Bar]:
        return [b for b, _ in self._series(instrument_id) if provider in (None, b.provider)]

    def price_as_of(
        self,
        instrument_id: str,
        day: date,
        max_staleness_days: int = 5,
        provider: str | None = None,
    ) -> AsOfResult:
        key = (instrument_id, provider)
        if key not in self._daily:
            best: dict[date, tuple[Bar, int]] = {}  # most recently fetched provider per day
            for bar, fetched in self._series(instrument_id):
                if provider in (None, bar.provider) and (
                    bar.day not in best or fetched >= best[bar.day][1]
                ):
                    best[bar.day] = (bar, fetched)
            self._daily[key] = (
                list(best),
                [(b.day, b.close, b.adj_factor, b.provider) for b, _ in best.values()],
            )
        days, rows = self._daily[key]
        i = bisect_right(days, day)
        return _as_of(day, rows[i - 1] if i else None, max_staleness_days)

    def corporate_actions(self, instrument_id: str, as_of: date) -> list[CorporateAction]:
        if instrument_id not in self._actions:
            self._actions[instrument_id] = super().corporate_actions(instrument_id, date.max)
        return [a for a in self._actions[instrument_id] if a.ex_date <= as_of]
