"""Strategy construction from the stored spec and from versioned YAML configs.

A YAML config is a mapping with ``version`` (currently 1), ``kind`` and the
kind's parameters, e.g. (``docs/strategies.md`` has full examples)::

    version: 1
    kind: hybrid
    core: WORLD_ETF
    universe: [AAA, BBB, CCC]
    holdings: 2
    min_advantage: 0.15

The parsed mapping is what the portfolio stores; its ``kind@version`` is the
strategy reference written to every decision record.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import yaml

from foliosimlab.strategy.agents import CoreSatelliteStrategy, HybridStrategy, PassiveStrategy
from foliosimlab.strategy.base import (
    HoldStrategy,
    RebalanceStrategy,
    Strategy,
    SwitchStrategy,
    TargetWeightsStrategy,
)
from foliosimlab.strategy.crisis import CrisisRules

SUPPORTED_VERSIONS = (1,)
KINDS = ("hold", "target_weights", "switch", "rebalance", "passive", "core_satellite", "hybrid")


def parse_strategy_yaml(text: str) -> dict[str, Any]:
    """Parse and validate a YAML strategy config; raises ``ValueError`` if unusable."""
    try:
        spec = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML: {exc}") from exc
    from foliosimlab.strategy.inputs import check_shape  # inputs imports this module

    if not isinstance(spec, dict):
        raise ValueError("strategy config must be a mapping")
    if spec.get("version") not in SUPPORTED_VERSIONS:
        raise ValueError(f"unsupported strategy config version {spec.get('version')!r}")
    check_shape(spec)  # validates kind, keys and parameters
    return spec


def make_strategy(spec: dict[str, Any]) -> Strategy:
    strategy = _build(spec)
    CrisisRules.parse(spec, strategy)  # validates the optional crisis rules
    return strategy


def _build(spec: dict[str, Any]) -> Strategy:
    version = spec.get("version", 1)
    if version not in SUPPORTED_VERSIONS:
        raise ValueError(f"unsupported strategy config version {version!r}")
    kind = spec.get("kind")
    try:
        if kind == "hold":
            return HoldStrategy()
        if kind == "target_weights":
            return TargetWeightsStrategy({k: Decimal(str(v)) for k, v in spec["weights"].items()})
        if kind == "rebalance":
            return RebalanceStrategy(
                {k: Decimal(str(v)) for k, v in spec["weights"].items()},
                Decimal(str(spec.get("band", "0.05"))),
            )
        if kind == "switch":
            return SwitchStrategy({k: Decimal(str(v)) for k, v in spec["weights"].items()})
        if kind == "passive":
            return PassiveStrategy(spec)
        if kind == "core_satellite":
            return CoreSatelliteStrategy(spec)
        if kind == "hybrid":
            return HybridStrategy(spec)
    except KeyError as exc:
        raise ValueError(f"strategy {kind!r} needs parameter {exc.args[0]!r}") from exc
    raise ValueError(f"unknown strategy kind {kind!r}")
