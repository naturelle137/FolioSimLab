"""Concentration and currency risk of a portfolio on one date (pure functions, ``Decimal`` only).

Weights are shares of the summed market value of all held positions (cash excluded), so they
add up to one. Every ratio is rounded half-even to ``WEIGHT_PLACES`` decimals at the output
boundary only; the Herfindahl index is computed from the unrounded weights.

Scope limits, reported to the user rather than approximated:

* Funds/ETFs count as one position in their fund currency; there is no holdings look-through
  (``Position.look_through`` is always ``"not_looked_through"`` for funds).
* Sector exposure uses only a sector the instrument carries. The instrument master has no
  sector field yet, so callers pass ``None`` and the exposure lands in ``"unknown"`` -- a sector
  is never guessed from names, tickers or fund types.
* A position without a usable price makes the whole result ``incomplete`` (no weights): a gap is
  never filled with an invented price.

Herfindahl-Hirschman index: ``HHI = sum(w_i ** 2)`` over position weights ``w_i`` (1/n for ``n``
equal positions, 1 for a single position); a standard concentration measure, not a tax rule.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

WEIGHT_PLACES = Decimal("0.000001")
TOP_N = (1, 3, 5)
UNKNOWN = "unknown"
NOT_LOOKED_THROUGH = "not_looked_through"


@dataclass(frozen=True)
class Position:
    instrument_id: str
    value: Decimal | None  # market value as of the date; ``None`` = no usable price
    currency: str
    asset_type: str  # "equity" | "fund"
    sector: str | None = None  # only a sector the instrument really carries


def _q(v: Decimal) -> Decimal:
    return v.quantize(WEIGHT_PLACES, rounding=ROUND_HALF_EVEN)


def _split(values: dict[str, Decimal], total: Decimal) -> dict[str, str]:
    return {k: str(_q(v / total)) for k, v in sorted(values.items())}


def compute_risk(positions: Sequence[Position]) -> dict[str, Any]:
    """Risk breakdown; ``status`` is ``empty``, ``incomplete`` (unpriced positions) or ``ok``."""
    held = [p for p in positions if p.value != 0]
    missing = sorted(p.instrument_id for p in held if p.value is None)
    result: dict[str, Any] = {"status": "ok", "unpriced": missing}
    if not held:
        return {**result, "status": "empty"}
    if missing:
        return {**result, "status": "incomplete"}
    priced = [(p, p.value) for p in held if p.value is not None]
    total = sum((v for _, v in priced), Decimal(0))
    if total <= 0:
        return {**result, "status": "incomplete"}  # short/negative values: not modelled
    weights = sorted(((v / total, p) for p, v in priced), key=lambda t: (-t[0], t[1].instrument_id))
    by_currency: dict[str, Decimal] = {}
    by_type: dict[str, Decimal] = {}
    by_sector: dict[str, Decimal] = {}
    for p, v in priced:
        by_currency[p.currency] = by_currency.get(p.currency, Decimal(0)) + v
        by_type[p.asset_type] = by_type.get(p.asset_type, Decimal(0)) + v
        sector = p.sector or UNKNOWN
        by_sector[sector] = by_sector.get(sector, Decimal(0)) + v
    return {
        **result,
        "total": str(total),
        "positions": [
            {
                "instrument_id": p.instrument_id,
                "weight": str(_q(w)),
                "value": str(p.value),
                "currency": p.currency,
                "asset_type": p.asset_type,
                "sector": p.sector or UNKNOWN,
                "look_through": NOT_LOOKED_THROUGH if p.asset_type == "fund" else None,
            }
            for w, p in weights
        ],
        "top_n": {str(n): str(_q(sum((w for w, _ in weights[:n]), Decimal(0)))) for n in TOP_N},
        "herfindahl": str(_q(sum((w * w for w, _ in weights), Decimal(0)))),
        "currency": _split(by_currency, total),
        "asset_type": _split(by_type, total),
        "sector": _split(by_sector, total),
        "not_looked_through": sorted(p.instrument_id for p, _ in priced if p.asset_type == "fund"),
    }
