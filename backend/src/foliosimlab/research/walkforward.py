"""Walk-forward evaluation with purging and embargo.

*Split generator* (pure, on a sorted list of calendar days, i.e. sample indices):

* Fold ``k`` has the test window ``[first + k*step, first + k*step + test_size)`` with
  ``first = train_size``; folds are generated while the window fits the calendar.
* Train candidates are the days before the test window: all of them (``expanding``) or the
  last ``train_size`` (``rolling``).
* **Purge**: a train sample ``i`` has a label spanning ``i .. i + purge`` (``purge`` =
  label horizon in samples). It is dropped when that span reaches the test window, i.e.
  when ``i + purge >= test_start`` (López de Prado, *Advances in Financial Machine
  Learning*, ch. 7.4.1).
* **Embargo**: the ``embargo`` samples after the end of every *earlier* test window are
  dropped from the train set of later folds (ibid., 7.4.2).

*Runner*: every fold runs the configured strategy through the ``sim`` engine in a fresh
throw-away ledger, starting on the first test day and stopping on the last test day, so
the simulated clock is bounded to the fold; all prices are read point-in-time by the
engine. The strategies of this code base have no fitting step, so the train window is
recorded (and available as warm-up history through ``as_of`` reads) but nothing is
estimated on it. The benchmark (buy-and-hold of one instrument, same costs and taxes) is
simulated the same way. The benchmark must be registered (``research.benchmarks``) with
id and version before the run is configured; the run refuses to start if it is unknown,
changed after registration or registered after ``configured_at``. Fold definitions,
benchmark id/version/hash, the optional feature snapshot id (verified against its manifest
and stored rows; missing or altered snapshots stop the run) and the config hash are fixed
before the first simulation starts and are part of the report.

Not investment advice; descriptive statistics of a simulation.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import Buy, Sell
from foliosimlab.core.instruments import Instrument
from foliosimlab.data.store import MarketStore
from foliosimlab.perf import metrics
from foliosimlab.perf.compare import benchmark_config, external_flows
from foliosimlab.research.benchmarks import BenchmarkRef, BenchmarkRegistry
from foliosimlab.research.features import verify_snapshot
from foliosimlab.sim.clock import trading_days
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.received import announced_instruments

CREATED_AT = datetime(2000, 1, 1, tzinfo=UTC)  # fixed: reports must be reproducible
REPORT_VERSION = 9  # 8, 9: risk figures annualised by the spacing of the prices (#321, #325)


class Mode(StrEnum):
    EXPANDING = "expanding"
    ROLLING = "rolling"


@dataclass(frozen=True, slots=True)
class SplitSpec:
    mode: Mode
    train_size: int  # samples (calendar days); also the offset of the first test window
    test_size: int
    step: int | None = None  # distance between test windows; default ``test_size``
    purge: int = 0  # label horizon in samples
    embargo: int = 0  # samples dropped after each earlier test window

    def __post_init__(self) -> None:
        if self.train_size < 1 or self.test_size < 1:
            raise ValueError("train_size and test_size must be positive")
        if self.step is not None and self.step < 1:
            raise ValueError("step must be positive")
        if self.purge < 0 or self.embargo < 0:
            raise ValueError("purge and embargo must not be negative")

    @property
    def stride(self) -> int:
        return self.step or self.test_size

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode.value, "train_size": self.train_size,
                "test_size": self.test_size, "step": self.stride,
                "purge": self.purge, "embargo": self.embargo}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Fold:
    index: int
    train: tuple[int, ...]  # sample indices, ascending, after purge and embargo
    test: tuple[int, ...]  # contiguous sample indices
    purged: int  # train candidates dropped by the purge
    embargoed: int  # train candidates dropped by the embargo


def make_folds(n: int, spec: SplitSpec) -> list[Fold]:
    """Folds over ``n`` calendar samples (indices ``0..n-1``)."""
    folds: list[Fold] = []
    start = spec.train_size
    while start + spec.test_size <= n:
        lo = 0 if spec.mode is Mode.EXPANDING else start - spec.train_size
        embargoed_idx: set[int] = set()
        for prev in folds:
            end = prev.test[-1]
            embargoed_idx.update(range(end + 1, end + 1 + spec.embargo))
        candidates = [i for i in range(lo, start) if i not in embargoed_idx]
        train = tuple(i for i in candidates if i + spec.purge < start)
        folds.append(
            Fold(
                len(folds),
                train,
                tuple(range(start, start + spec.test_size)),
                len(candidates) - len(train),
                (start - lo) - len(candidates),
            )
        )
        start += spec.stride
    return folds


@dataclass(frozen=True, slots=True)
class WalkForwardSpec:
    sim: SimConfig  # ``start_date`` is replaced per fold
    benchmark: BenchmarkRef
    configured_at: datetime  # when the run was configured; the benchmark must predate it
    splits: SplitSpec
    calendar_start: date | None = None
    calendar_end: date | None = None
    feature_snapshot: str | None = None  # feature snapshot id (``research.features``)

    def to_dict(self) -> dict[str, Any]:
        sim = self.sim.to_dict()
        del sim["start_date"]
        return {
            "sim": sim,
            "benchmark": {"id": self.benchmark.id, "version": self.benchmark.version},
            "configured_at": self.configured_at.isoformat(),
            "splits": self.splits.to_dict(),
            "calendar_start": _iso(self.calendar_start),
            "calendar_end": _iso(self.calendar_end),
            "feature_snapshot": self.feature_snapshot,
        }


def _iso(d: date | None) -> str | None:
    return None if d is None else d.isoformat()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


class _Loader(yaml.SafeLoader):
    """YAML/JSON loader that keeps floats as their literal text, so Decimals stay exact."""


def _float_as_text(loader: yaml.SafeLoader, node: yaml.Node) -> str:
    return str(loader.construct_scalar(node))  # type: ignore[arg-type]


_Loader.add_constructor("tag:yaml.org,2002:float", _float_as_text)


def parse_spec(text: str) -> WalkForwardSpec:
    """Parse a YAML or JSON config (JSON is a YAML subset); floats are read as exact text."""
    raw = yaml.load(text, Loader=_Loader)  # noqa: S506 - SafeLoader subclass
    if not isinstance(raw, dict):
        raise ValueError("walk-forward config must be a mapping")
    for key in ("sim", "benchmark", "configured_at", "splits"):
        if key not in raw:
            raise ValueError(f"walk-forward config lacks {key!r}")
    sim = dict(raw["sim"])
    base = SimConfig(
        tuple(sim["instruments"]), date(2000, 1, 1), Decimal(str(sim["start_capital"]))
    ).to_dict()
    base.update({k: (str(v) if isinstance(v, int | Decimal) and k != "savings_day" else v)
                 for k, v in sim.items() if k not in ("strategy", "joint")})  # fmt: skip
    base.update({k: sim[k] for k in ("strategy", "joint") if k in sim})
    base["start_date"] = "2000-01-01"
    sp = dict(raw["splits"])
    splits = SplitSpec(
        Mode(sp["mode"]),
        int(sp["train_size"]),
        int(sp["test_size"]),
        None if sp.get("step") is None else int(sp["step"]),
        int(sp.get("purge", 0)),
        int(sp.get("embargo", 0)),
    )
    bm = raw["benchmark"]
    if not isinstance(bm, dict) or "id" not in bm or "version" not in bm:
        raise ValueError("walk-forward config 'benchmark' needs id and version")
    cfg_at = raw["configured_at"]
    configured_at = cfg_at if isinstance(cfg_at, datetime) else datetime.fromisoformat(str(cfg_at))
    if configured_at.tzinfo is None:
        raise ValueError("configured_at must carry a UTC offset")
    return WalkForwardSpec(
        SimConfig.from_dict(base),
        BenchmarkRef(str(bm["id"]), int(bm["version"])),
        configured_at,
        splits,
        _date(raw.get("calendar_start")),
        _date(raw.get("calendar_end")),
        None if raw.get("feature_snapshot") is None else str(raw["feature_snapshot"]),
    )


def _date(v: Any) -> date | None:
    if v is None:
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def config_hash(
    spec: WalkForwardSpec, calendar: Sequence[date], folds: Sequence[Fold], benchmark_hash: str
) -> str:
    """SHA-256 over the normalised spec, the benchmark hash and the fold definitions."""
    payload = {
        "spec": spec.to_dict(),
        "benchmark_hash": benchmark_hash,
        "folds": [_fold_def(f, calendar) for f in folds],
    }
    return hashlib.sha256(_canonical(payload).encode()).hexdigest()


def _segments(idx: Sequence[int], calendar: Sequence[date]) -> list[list[str]]:
    out: list[list[str]] = []
    for i in idx:
        if out and out[-1][1] == calendar[i - 1].isoformat():
            out[-1][1] = calendar[i].isoformat()
        else:
            out.append([calendar[i].isoformat(), calendar[i].isoformat()])
    return out


def _fold_def(f: Fold, calendar: Sequence[date]) -> dict[str, Any]:
    return {
        "index": f.index,
        "train_segments": _segments(f.train, calendar),
        "train_samples": len(f.train),
        "purged": f.purged,
        "embargoed": f.embargoed,
        "test_start": calendar[f.test[0]].isoformat(),
        "test_end": calendar[f.test[-1]].isoformat(),
        "test_samples": len(f.test),
    }


# -- running ---------------------------------------------------------------------------


def _dec(x: Decimal | None) -> str | None:
    return None if x is None else str(x)


def _run_portfolio(
    config: SimConfig,
    end: date,
    store: MarketStore,
    instruments: Mapping[str, Instrument],
    work: Path,
) -> dict[str, Any]:
    engine = make_engine(work, scratch=True)
    try:
        run_migrations(engine)
        ledger = LedgerService(engine)
        received = [i for i in announced_instruments(store, config.instruments) if i in instruments]
        for iid in (*config.instruments, *received):
            ledger.add_instrument(instruments[iid])
        sim = Simulator(ledger, store, engine)
        sim.create("p", "walkforward", config, CREATED_AT, kind="simulation")
        sim.advance("p", end)
        with engine.connect() as c:
            rows = c.execute(
                text(
                    "SELECT day, total_cents, unpriced FROM valuation_snapshot "
                    "WHERE portfolio_id='p' ORDER BY day"
                )
            ).all()
        ledger_events = ledger.events("p")
        flows = external_flows(ledger_events)
    finally:
        engine.dispose()  # Windows: the directory cannot be removed while it is open
    if any(r.unpriced for r in rows):
        return {"status": "unpriced_positions", "metrics": None}
    if len(rows) < 2:
        return {"status": "too_few_days", "metrics": None}
    series = [(date.fromisoformat(r.day), Decimal(r.total_cents).scaleb(-2)) for r in rows]
    traded = [e.quantity * e.price for e in ledger_events if isinstance(e, Buy | Sell)]
    return {
        "status": "ok",
        "metrics": _metrics(series, flows),
        "turnover": _dec(metrics.turnover(traded, series)),  # traded value / mean NAV
    }


METRIC_NAMES = ("twr", "cagr", "volatility", "max_drawdown", "sharpe")


def _metrics(series: metrics.Series, flows: metrics.Flows) -> dict[str, str | None]:
    risk = metrics.risk_figures(series, flows)
    # Every fold is a new portfolio: its first day is part of the return.
    index = metrics.twr_index(series, flows, inception=True)
    growth, drawdown, _ = metrics.index_growth(index, series)
    return {
        "twr": _dec(metrics.twr(series, flows, inception=True)),
        "cagr": _dec(growth),
        "volatility": _dec(risk["volatility"]),
        "max_drawdown": _dec(drawdown),
        "sharpe": _dec(risk["sharpe"]),
        **(
            {
                "annualisation_flag": risk["annualisation_flag"],
                "steps_per_year": _dec(risk["steps_per_year"]),
            }
            if "annualisation_flag" in risk
            else {}
        ),
    }


def _aggregate(values: Sequence[Decimal]) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0, "mean": None, "std": None}
    mean = sum(values, Decimal(0)) / n
    std = None
    if n > 1:
        std = (sum(((v - mean) ** 2 for v in values), Decimal(0)) / (n - 1)).sqrt()
    q = Decimal("0.0000000001")
    return {
        "n": n,
        "mean": str(mean.quantize(q)),
        "std": None if std is None else str(std.quantize(q)),
    }


def run_walkforward(
    spec: WalkForwardSpec,
    store: MarketStore,
    instruments: Mapping[str, Instrument],
    registry: BenchmarkRegistry,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Run all folds and return the JSON-serialisable report (deterministic).

    Raises ``BenchmarkError`` before any simulation if the benchmark is unregistered,
    changed or registered after the run was configured.
    """
    bench, reg = benchmark_config(registry, spec.benchmark, spec.configured_at, spec.sim)
    ids = (*spec.sim.instruments, *bench.instruments)
    missing = [i for i in ids if i not in instruments]
    if missing:
        raise ValueError(f"instruments not available: {', '.join(sorted(set(missing)))}")
    calendar = trading_days(
        store,
        spec.sim.instruments,
        None if spec.calendar_start is None else _prev(spec.calendar_start),
        spec.calendar_end,
    )
    snapshot = _snapshot_ref(spec, store)
    folds = make_folds(len(calendar), spec.splits)
    if not folds:
        raise ValueError("the calendar is too short for a single fold")
    # Everything below is fixed before the first simulation runs.
    chash = config_hash(spec, calendar, folds, reg.content_hash)
    definitions = [_fold_def(f, calendar) for f in folds]
    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="foliosimlab-wf-") as tmp:
        for f, d in zip(folds, definitions, strict=True):
            start, end = calendar[f.test[0]], calendar[f.test[-1]]
            row: dict[str, Any] = dict(d)
            if snapshot is not None:
                row.update(snapshot_id=snapshot["snapshot_id"], features=snapshot["features"])
            for key, cfg in (("strategy", spec.sim), ("benchmark", bench)):
                work = Path(tmp) / f"{f.index}-{key}"
                cfg = _with_start(cfg, start)
                row[key] = _run_portfolio(cfg, end, store, instruments, work)
            results.append(row)
            if progress is not None:
                progress(f.index + 1, len(folds))
    aggregate: dict[str, Any] = {}
    for name in METRIC_NAMES:
        vals = [
            Decimal(r["strategy"]["metrics"][name])
            for r in results
            if r["strategy"]["metrics"] and r["strategy"]["metrics"][name] is not None
        ]
        aggregate[name] = _aggregate(vals)
    excess = [
        Decimal(r["strategy"]["metrics"]["twr"]) - Decimal(r["benchmark"]["metrics"]["twr"])
        for r in results
        if r["strategy"]["metrics"] and r["benchmark"]["metrics"]
        and r["strategy"]["metrics"]["twr"] is not None
        and r["benchmark"]["metrics"]["twr"] is not None
    ]  # fmt: skip
    aggregate["excess_twr_vs_benchmark"] = _aggregate(excess)
    return {
        "report_version": REPORT_VERSION,
        "config_hash": chash,
        "benchmark": {
            "id": reg.definition.id,
            "version": reg.definition.version,
            "hash": reg.content_hash,
            "registered_at": reg.registered_at.isoformat(),
        },
        "feature_snapshot": snapshot,
        "spec": spec.to_dict(),
        "disclaimer": "Descriptive statistics of a simulation; not investment advice.",
        "folds": results,
        "aggregate": aggregate,
    }


def _snapshot_ref(spec: WalkForwardSpec, store: MarketStore) -> dict[str, Any] | None:
    """Verified id and feature name/version list of the configured snapshot, if any."""
    if spec.feature_snapshot is None:
        return None
    manifest = verify_snapshot(store.data_dir, spec.feature_snapshot)
    versions = sorted(manifest["feature_versions"].items())
    return {
        "snapshot_id": spec.feature_snapshot,
        "features": [{"name": n, "version": v} for n, v in versions],
    }


def _prev(d: date) -> date:
    return date.fromordinal(d.toordinal() - 1)


def _with_start(cfg: SimConfig, start: date) -> SimConfig:
    return SimConfig.from_dict({**cfg.to_dict(), "start_date": start.isoformat()})


def report_json(report: Mapping[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True) + "\n"
