"""Checks for a strategy spec a user supplies (creation, new version, what-if, variants).

A strategy naming an instrument it cannot trade, or carrying a mistyped key, would run and
silently do nothing (or use the default). These checks reject it before anything is stored or
simulated. They apply to *input only*: the engine builds stored strategies with
``make_strategy`` alone, so old portfolios keep opening and replaying unchanged.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from typing import Any

from foliosimlab.strategy.factory import make_strategy

INSTRUMENT_KEYS = ("instrument", "core", "satellites", "universe", "weights")

# Keys every kind takes: the config header, ``Common`` (docs/strategies.md) and crisis rules.
_COMMON_KEYS = {"version", "kind", "crisis", "cash_reserve", "min_order", "deploy_threshold"}
_LIMIT_KEYS = {"max_single_stock_weight", "max_direct_stock_allocation"}
_KIND_KEYS: dict[str, set[str]] = {
    "hold": set(),
    "target_weights": {"weights"},
    "switch": {"weights"},
    "rebalance": {"weights", "band"},
    "passive": {"instrument"},
    "core_satellite": {"core", "core_weight", "satellites", "rebalancing", "band"} | _LIMIT_KEYS,
    "hybrid": {
        "core", "universe", "holdings", "factor_weights", "min_advantage", "tax_aware",
        "momentum_lookback_days", "momentum_skip_days", "value_window_days",
        "quality_window_days",
    } | _LIMIT_KEYS,
}  # fmt: skip


class StrategyReferenceError(ValueError):
    """An instrument the strategy names cannot be used; the message is the API message key."""


def named_instruments(spec: dict[str, Any]) -> list[str]:
    """Instrument ids the strategy config trades."""
    out: list[str] = []
    for key in INSTRUMENT_KEYS:
        ref = spec.get(key)
        names = ref if isinstance(ref, dict | list) else [] if ref is None else [ref]
        out += [str(iid) for iid in names]  # ``str`` as the strategies read them
    return out


def check_targets(spec: dict[str, Any], already: dict[str, Any] | None = None) -> None:
    """Instrument keys must hold what the strategy can read; ``ValueError`` naming the key.

    An empty ``instrument``/``core`` (``null``) or a list there, like a bare string as
    ``satellites``/``universe``, would run and trade nothing. Values taken over unchanged from
    the stored strategy ``already`` are not judged again.
    """
    for key in ("instrument", "core", "satellites", "universe"):
        if key not in spec or (already and key in already and already[key] == spec[key]):
            continue
        value = spec[key]
        if key in ("instrument", "core"):
            if value is None or isinstance(value, dict | list):
                raise ValueError(f"{key} must name an instrument")
        elif not isinstance(value, list):  # a bare string would be read letter by letter
            raise ValueError(f"{key} must be a list")


def check_shape(spec: dict[str, Any]) -> None:
    """Unknown top-level keys and unusable parameters; ``ValueError`` naming the problem."""
    kind = spec.get("kind")
    known = _KIND_KEYS.get(kind) if isinstance(kind, str) else None
    if known is not None:  # an unknown kind is reported by ``make_strategy``
        unknown = sorted(str(k) for k in spec if k not in _COMMON_KEYS | known)
        if unknown:
            raise ValueError(f"unknown strategy parameter '{unknown[0]}' for kind '{kind}'")
        check_targets(spec)
    try:
        make_strategy(spec)
    except (TypeError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f"invalid strategy parameter: {exc}") from exc


def check_references(
    spec: dict[str, Any],
    instruments: Collection[str],
    exists: Callable[[str], bool],
    already: dict[str, Any] | None = None,
) -> None:
    """Traded instruments must belong to the portfolio, the crisis benchmark must be known.

    ``already``: a stored strategy the spec was derived from; its own references are not
    judged again.
    """
    old = set(named_instruments(already or {}))
    for iid in named_instruments(spec):
        if iid not in instruments and iid not in old:
            raise StrategyReferenceError(f"sim.instrument_not_in_portfolio:{iid}")
    benchmark = _benchmark(spec)
    if benchmark is not None and benchmark != _benchmark(already or {}) and not exists(benchmark):
        raise StrategyReferenceError(f"sim.instrument_unknown:{benchmark}")


def _benchmark(spec: dict[str, Any]) -> str | None:
    crisis = spec.get("crisis")
    value = crisis.get("benchmark") if isinstance(crisis, dict) else None
    return None if value is None else str(value)
