"""Shared helpers for the walk-forward and benchmark tests."""

import csv
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.ports import Bar
from foliosimlab.data.store import MarketStore
from foliosimlab.research.benchmarks import BenchmarkRegistry

FIXTURE = Path(__file__).parent / "fixtures" / "walkforward_bars.csv"
CONFIG = """
sim:
  instruments: [AAA, BBB]
  start_capital: 1000
  savings_amount: 100
  broker_profile: neobroker
  strategy: {kind: target_weights, weights: {AAA: "0.5", BBB: "0.5"}}
benchmark: {id: bbb, version: 1}
configured_at: "2024-04-01T00:00:00+00:00"
splits: {mode: expanding, train_size: 30, test_size: 15, purge: 2, embargo: 1}
"""


BENCH_YAML = """
benchmarks:
  - {id: bbb, version: 1, kind: single_instrument, instruments: [BBB],
     rebalancing: cashflow, currency: EUR}
"""


def make_registry(tmp: Path, yaml_text: str = BENCH_YAML) -> BenchmarkRegistry:
    engine = make_engine(tmp)
    run_migrations(engine)
    file = tmp / "benchmarks.yaml"
    file.write_text(yaml_text, encoding="utf-8")
    registry = BenchmarkRegistry(engine, file)
    registry.register(datetime(2024, 3, 1, tzinfo=UTC))
    return registry


def load_bars(tmp: Path) -> MarketStore:
    store = MarketStore(tmp)
    with FIXTURE.open() as fh:
        bars = [
            Bar(r["instrument_id"], date.fromisoformat(r["day"]), D(r["close"]), None, None,
                "synthetic", f"synthetic:{r['instrument_id']}:{r['day']}")
            for r in csv.DictReader(fh)
        ]  # fmt: skip
    store.write_bars(bars, datetime(2024, 4, 1, tzinfo=UTC))
    return store


def constant_bars(tmp: Path, closes: dict[str, list[D]]) -> MarketStore:
    """A store with the given closes, one per calendar day from 2024-01-01."""
    store = MarketStore(tmp)
    bars = [
        Bar(i, date(2024, 1, 1) + timedelta(days=n), close, None, None, "synthetic", f"s:{i}:{n}")
        for i, values in closes.items()
        for n, close in enumerate(values)
    ]
    store.write_bars(bars, datetime(2024, 4, 1, tzinfo=UTC))
    return store


INSTRUMENTS = {i: Instrument(i, InstrumentType.STOCK, "EUR") for i in ("AAA", "BBB")}
