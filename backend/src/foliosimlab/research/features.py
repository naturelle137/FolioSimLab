"""Feature definitions and immutable feature snapshots (Parquet, read through DuckDB).

A *feature* is ``(name, inputs, function, version)`` computed per instrument and decision
date. Decision time is the end of the decision date (UTC): bars with ``day <= date`` and
observations with ``available_at <= decision time`` are visible, nothing later. Bars carry
no ``available_at`` yet (see ``docs/architecture.md``); their close is assumed known on its
day.

Price features use the adjusted close (``close * adj_factor``). A bar without
``adj_factor`` makes the feature ``missing`` instead of falling back to the raw close.
A reference price is the latest bar on/before the target date, at most
``MAX_STALENESS_DAYS`` calendar days old, otherwise ``missing``. Nothing is interpolated or
filled; a cell that cannot be computed carries ``status = "missing"`` and a ``reason``.

Values are ``Decimal`` rounded half-even to ``VALUE_SCALE`` places, stored as
``decimal128(38, 12)``. Volatility is the *sample* standard deviation (n-1) of daily simple
returns over the last 60 returns, not annualised. Descriptive statistics, not advice.

Snapshot layout: ``<data_dir>/features/<snapshot_id>.parquet`` and
``<snapshot_id>.manifest.json``. ``snapshot_id`` = SHA-256 of the canonical rows plus
feature name/version pairs, so identical inputs give the identical id. The manifest also
records input data fingerprints and the code version (not part of the id). Existing
snapshots are never rewritten.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import os
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from foliosimlab import __version__
from foliosimlab.data.observations import ObservationStatus, ObservationStore
from foliosimlab.data.ports import (
    Bar,
    CorporateAction,
    CorporateActionKind,
    effective_actions,
)
from foliosimlab.data.store import MarketStore

MAX_STALENESS_DAYS = 5
VOL_WINDOW = 60
VALUE_SCALE = 12
_QUANT = Decimal(1).scaleb(-VALUE_SCALE)
FEATURE_SCHEMA = pa.schema(
    [
        ("decision_date", pa.date32()),
        ("instrument_id", pa.string()),
        ("feature", pa.string()),
        ("version", pa.int32()),
        ("value", pa.decimal128(38, VALUE_SCALE)),
        ("status", pa.string()),  # "ok" | "missing"
        ("reason", pa.string()),
    ]
)


@dataclass(frozen=True)
class Cell:
    value: Decimal | None
    reason: str = ""  # set iff value is None

    @staticmethod
    def ok(v: Decimal) -> Cell:
        return Cell(v.quantize(_QUANT, rounding=ROUND_HALF_EVEN))

    @staticmethod
    def missing(reason: str) -> Cell:
        return Cell(None, reason)


class Inputs:
    """Point-in-time view of the data for one instrument; records what it handed out."""

    def __init__(
        self, market: MarketStore, observations: ObservationStore, instrument_id: str
    ) -> None:
        self.instrument_id = instrument_id
        self._market = market
        self._obs = observations
        self.bars: list[Bar] = []
        seen: dict[date, Bar] = {}
        for b in market.bars(instrument_id):  # ordered by day, provider; last provider wins
            seen[b.day] = b
        self.bars = [seen[d] for d in sorted(seen)]
        self._actions: list[CorporateAction] | None = None
        self.observed: set[tuple[str, str, str, str, str]] = set()
        self.decision_date = date.min

    def at(self, d: date) -> Inputs:
        self.decision_date = d
        return self

    @property
    def actions(self) -> list[CorporateAction]:
        if self._actions is None:
            self._actions = self._market.corporate_actions(self.instrument_id, date.max)
        return self._actions

    def visible_bars(self) -> list[Bar]:
        return [b for b in self.bars if b.day <= self.decision_date]

    def bar_on_or_before(self, d: date) -> Bar | None:
        """Latest visible bar on/before ``d``, at most MAX_STALENESS_DAYS old."""
        best = None
        for b in self.visible_bars():
            if b.day > d:
                break
            best = b
        if best is None or (d - best.day).days > MAX_STALENESS_DAYS:
            return None
        return best

    def observation(self, field_name: str) -> Decimal | tuple[Decimal, datetime] | None:
        r = self._obs.as_of(self.instrument_id, field_name, decision_time(self.decision_date))
        if r.status is ObservationStatus.MISSING or r.observation is None:
            return None
        o = r.observation
        if not isinstance(o.value, Decimal):
            return None
        self.observed.add(
            (field_name, str(o.value), o.observed_at.isoformat(), o.available_at.isoformat(),
             o.source_ref)
        )  # fmt: skip
        return o.value, o.observed_at


def decision_time(d: date) -> datetime:
    return datetime.combine(d, time.max, tzinfo=UTC)


def months_back(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def _adj(b: Bar) -> Decimal | None:
    return None if b.adj_factor is None else b.close * b.adj_factor


def _price(inp: Inputs, d: date) -> tuple[Decimal | None, str]:
    b = inp.bar_on_or_before(d)
    if b is None:
        return None, f"no_bar_near_{d.isoformat()}"
    p = _adj(b)
    return (p, "") if p is not None else (None, "no_adjusted_close")


def _return(inp: Inputs, start: date, end: date) -> Cell:
    p0, r0 = _price(inp, start)
    p1, r1 = _price(inp, end)
    if p0 is None or p1 is None:
        return Cell.missing(r0 or r1)
    if p0 == 0:
        return Cell.missing("zero_price")
    return Cell.ok(p1 / p0 - 1)


def trailing_return(months: int, skip_months: int = 0) -> Callable[[Inputs], Cell]:
    def fn(inp: Inputs) -> Cell:
        d = inp.decision_date
        return _return(inp, months_back(d, months), months_back(d, skip_months))

    return fn


def volatility_60d(inp: Inputs) -> Cell:
    last = inp.bar_on_or_before(inp.decision_date)
    if last is None:
        return Cell.missing("no_recent_bar")
    window = [b for b in inp.visible_bars() if b.day <= last.day][-(VOL_WINDOW + 1) :]
    if len(window) < VOL_WINDOW + 1:
        return Cell.missing("insufficient_history")
    prices = [_adj(b) for b in window]
    if any(p is None or p == 0 for p in prices):
        return Cell.missing("no_adjusted_close")
    rets = [p1 / p0 - 1 for p0, p1 in zip(prices, prices[1:], strict=False)]  # type: ignore[operator]
    mean = sum(rets, Decimal(0)) / len(rets)
    var = sum(((r - mean) ** 2 for r in rets), Decimal(0)) / (len(rets) - 1)
    return Cell.ok(var.sqrt())


def max_drawdown_12m(inp: Inputs) -> Cell:
    d = inp.decision_date
    start = months_back(d, 12)
    first = inp.bar_on_or_before(start)
    last = inp.bar_on_or_before(d)
    if first is None or last is None:
        return Cell.missing("insufficient_history")
    window = [b for b in inp.visible_bars() if first.day <= b.day <= last.day]
    prices = [_adj(b) for b in window]
    if any(p is None or p == 0 for p in prices):
        return Cell.missing("no_adjusted_close")
    peak, worst = prices[0], Decimal(0)
    for p in prices:
        assert p is not None and peak is not None
        peak = max(peak, p)
        worst = min(worst, p / peak - 1)
    return Cell.ok(worst)


def dividend_yield_ttm(inp: Inputs) -> Cell:
    d = inp.decision_date
    last = inp.bar_on_or_before(d)
    if last is None:
        return Cell.missing("no_recent_bar")
    start = months_back(d, 12)
    if inp.bar_on_or_before(start) is None:
        return Cell.missing("insufficient_history")
    acts = effective_actions(a for a in inp.actions if a.ex_date <= d)
    divs = [a for a in acts if a.kind is CorporateActionKind.DIVIDEND]
    if not divs:
        return Cell.missing("no_dividend_data")
    if any(a.kind is CorporateActionKind.SPLIT and start < a.ex_date for a in acts):
        return Cell.missing("split_in_window")  # dividends/price not on one share basis
    if last.close == 0:
        return Cell.missing("zero_price")
    total = sum((a.value for a in divs if start < a.ex_date), Decimal(0))
    return Cell.ok(total / last.close)


def ocf_margin(inp: Inputs) -> Cell:
    """Operating cash flow / revenue of the same fiscal period, from observations only."""
    ocf, rev = inp.observation("operating_cash_flow"), inp.observation("revenue")
    if ocf is None or rev is None:
        return Cell.missing("no_observation")
    assert isinstance(ocf, tuple) and isinstance(rev, tuple)
    if ocf[1] != rev[1]:
        return Cell.missing("period_mismatch")
    if rev[0] == 0:
        return Cell.missing("zero_revenue")
    return Cell.ok(ocf[0] / rev[0])


@dataclass(frozen=True)
class FeatureDef:
    name: str
    inputs: tuple[str, ...]
    fn: Callable[[Inputs], Cell]
    version: int = 1


FEATURES: dict[str, FeatureDef] = {
    f.name: f
    for f in (
        FeatureDef("ret_1m", ("bars",), trailing_return(1)),
        FeatureDef("ret_3m", ("bars",), trailing_return(3)),
        FeatureDef("ret_6m", ("bars",), trailing_return(6)),
        FeatureDef("ret_12m", ("bars",), trailing_return(12)),
        FeatureDef("mom_12_1", ("bars",), trailing_return(12, skip_months=1)),
        FeatureDef("vol_60d", ("bars",), volatility_60d),
        FeatureDef("max_drawdown_12m", ("bars",), max_drawdown_12m),
        FeatureDef("dividend_yield_ttm", ("bars", "corporate_actions"), dividend_yield_ttm),
        FeatureDef("ocf_margin", ("observations:operating_cash_flow", "observations:revenue"),
                   ocf_margin),
    )
}  # fmt: skip
DEFAULT_FEATURE_SET: tuple[str, ...] = tuple(FEATURES)


def _canonical_rows(rows: Sequence[Mapping[str, Any]]) -> list[list[str]]:
    return [
        [r["decision_date"].isoformat(), r["instrument_id"], r["feature"], str(r["version"]),
         "" if r["value"] is None else format(r["value"], "f"), r["status"], r["reason"]]
        for r in rows
    ]  # fmt: skip


def _sha(obj: object) -> str:
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def _fingerprint(inp: Inputs) -> dict[str, str]:
    return {
        "bars": _sha([[b.day.isoformat(), str(b.close), str(b.adj_factor), str(b.volume)]
                      for b in inp.bars]),
        "corporate_actions": _sha([[a.ex_date.isoformat(), a.kind.value, str(a.value)]
                                   for a in inp.actions]),
        "observations": _sha(sorted(inp.observed)),
    }  # fmt: skip


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str
    path: Path
    manifest: dict[str, Any] = field(compare=False)


def build_snapshot(
    data_dir: Path,
    universe: Sequence[str],
    dates: Sequence[date],
    feature_set: Sequence[str] = DEFAULT_FEATURE_SET,
) -> Snapshot:
    """Compute all features for ``universe x dates`` and write an immutable snapshot."""
    if not universe or not dates:
        raise ValueError("universe and dates must not be empty")
    unknown = [n for n in feature_set if n not in FEATURES]
    if unknown:
        raise ValueError(f"unknown features: {', '.join(unknown)}")
    defs = [FEATURES[n] for n in sorted(set(feature_set))]
    market, obs = MarketStore(data_dir), ObservationStore(data_dir)
    rows: list[dict[str, Any]] = []
    fingerprints: dict[str, dict[str, str]] = {}
    for iid in sorted(set(universe)):
        inp = Inputs(market, obs, iid)
        for d in sorted(set(dates)):
            inp.at(d)
            for f in defs:
                c = f.fn(inp)
                rows.append({
                    "decision_date": d, "instrument_id": iid, "feature": f.name,
                    "version": f.version, "value": c.value,
                    "status": "ok" if c.value is not None else "missing", "reason": c.reason,
                })  # fmt: skip
        fingerprints[iid] = _fingerprint(inp)
    versions = {f.name: f.version for f in defs}
    snapshot_id = _sha({"rows": _canonical_rows(rows), "features": versions})
    root = data_dir / "features"
    path = root / f"{snapshot_id}.parquet"
    manifest: dict[str, Any] = {
        "snapshot_id": snapshot_id,
        "feature_versions": versions,
        "universe": sorted(set(universe)),
        "dates": [d.isoformat() for d in sorted(set(dates))],
        "input_fingerprints": fingerprints,
        "code_version": __version__,
        "rows": len(rows),
    }
    if not path.exists():
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f".{uuid.uuid4().hex}.tmp"
        pq.write_table(pa.Table.from_pylist(rows, schema=FEATURE_SCHEMA), tmp)
        mtmp = root / f".{uuid.uuid4().hex}.tmp"
        mtmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(mtmp, root / f"{snapshot_id}.manifest.json")
        os.replace(tmp, path)
    else:  # identical content already stored: keep the original manifest untouched
        manifest = read_manifest(data_dir, snapshot_id)
    return Snapshot(snapshot_id, path, manifest)


def read_manifest(data_dir: Path, snapshot_id: str) -> dict[str, Any]:
    p = data_dir / "features" / f"{_safe_id(snapshot_id)}.manifest.json"
    return json.loads(p.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _safe_id(snapshot_id: str) -> str:
    if len(snapshot_id) != 64 or any(c not in "0123456789abcdef" for c in snapshot_id):
        raise ValueError(f"invalid snapshot id: {snapshot_id!r}")
    return snapshot_id


def read_snapshot(
    data_dir: Path,
    snapshot_id: str,
    instrument_id: str | None = None,
    feature: str | None = None,
    decision_date: date | None = None,
) -> list[dict[str, Any]]:
    """Rows of a snapshot via DuckDB, ordered by (date, instrument, feature)."""
    path = data_dir / "features" / f"{_safe_id(snapshot_id)}.parquet"
    if not path.is_file():
        raise ValueError(f"snapshot {snapshot_id} not found")
    with duckdb.connect(":memory:") as con:
        cur = con.execute(
            "select decision_date, instrument_id, feature, version, value, status, reason"
            " from read_parquet(?) where (? is null or instrument_id = ?)"
            " and (? is null or feature = ?) and (? is null or decision_date = ?)"
            " order by decision_date, instrument_id, feature",
            [path.as_posix(), instrument_id, instrument_id, feature, feature,
             decision_date, decision_date],
        )  # fmt: skip
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def verify_snapshot(data_dir: Path, snapshot_id: str) -> dict[str, Any]:
    """Manifest of a stored snapshot, after checking it against the Parquet content.

    Raises ``ValueError`` if the snapshot or its manifest is missing, the manifest names
    another id, its feature versions or row count differ from the stored rows, or the rows
    no longer hash to ``snapshot_id``.
    """
    rows = read_snapshot(data_dir, snapshot_id)  # raises if the Parquet file is missing
    try:
        manifest = read_manifest(data_dir, snapshot_id)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"snapshot {snapshot_id}: manifest unreadable ({exc})") from exc
    versions = {r["feature"]: r["version"] for r in rows}
    # the id hashes rows in build order (instrument, date, feature), not read order
    built = sorted(rows, key=lambda r: (r["instrument_id"], r["decision_date"], r["feature"]))
    if (
        manifest.get("snapshot_id") != snapshot_id
        or manifest.get("feature_versions") != versions
        or manifest.get("rows") != len(rows)
        or _sha({"rows": _canonical_rows(built), "features": versions}) != snapshot_id
    ):
        raise ValueError(f"snapshot {snapshot_id}: manifest or data altered")
    return manifest


@dataclass(frozen=True)
class FeatureConfig:
    universe: tuple[str, ...]
    dates: tuple[date, ...]
    features: tuple[str, ...] = DEFAULT_FEATURE_SET


def parse_config(text: str) -> FeatureConfig:
    """YAML/JSON: ``universe: [ids]``, ``dates: [YYYY-MM-DD]`` or ``{start, end, step_days}``."""
    import yaml

    raw = yaml.safe_load(text)
    if not isinstance(raw, dict) or "universe" not in raw or "dates" not in raw:
        raise ValueError("feature config needs 'universe' and 'dates'")
    rd = raw["dates"]
    if isinstance(rd, dict):
        start, end, step = _d(rd["start"]), _d(rd["end"]), int(rd.get("step_days", 1))
        if step < 1 or end < start:
            raise ValueError("invalid date range")
        dates = tuple(start + timedelta(days=i) for i in range(0, (end - start).days + 1, step))
    else:
        dates = tuple(_d(x) for x in rd)
    return FeatureConfig(
        tuple(str(u) for u in raw["universe"]), dates,
        tuple(raw.get("features") or DEFAULT_FEATURE_SET),
    )  # fmt: skip


def _d(v: object) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))
