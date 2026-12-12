"""Benchmark comparison: benchmark series are read through the benchmark registry only."""

from __future__ import annotations

from datetime import datetime

from foliosimlab.research.benchmarks import (
    BenchmarkRef,
    BenchmarkRegistry,
    Registration,
)
from foliosimlab.sim.config import GUARDRAIL_FIELDS, SimConfig


def benchmark_config(
    registry: BenchmarkRegistry, ref: BenchmarkRef, configured_at: datetime, base: SimConfig
) -> tuple[SimConfig, Registration]:
    """Sim config of a registered benchmark with the costs, taxes and cashflows of ``base``."""
    reg = registry.verify(ref, configured_at)
    d = reg.definition
    cfg = SimConfig.from_dict(
        {
            **base.to_dict(),
            **dict.fromkeys(GUARDRAIL_FIELDS),  # a benchmark is not subject to guardrails
            "instruments": list(d.instruments),
            "strategy": d.strategy(),
        }
    )
    return cfg, reg
