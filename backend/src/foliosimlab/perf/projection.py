"""Monte-Carlo goal projection by block bootstrap (pure functions, ``Decimal`` for money).

Method: the historical daily returns are cut into overlapping blocks of ``BLOCK_DAYS`` (one
month of trading days). Each simulated month draws one block start uniformly at random
(``random.Random(seed)``, so a fixed seed is deterministic) and compounds the block's daily
returns into one monthly growth factor ``g``. Blocks keep the short-range autocorrelation and
volatility clustering of the history; the draw itself is the only random part.

Per path and month: ``V <- V * g + c`` -- the monthly contribution ``c`` is paid at the end of
the month and earns nothing in its first month. For a constant return the result is the closed
form ``V0 * g**m + c * (g**m - 1) / (g - 1)`` (``V0 * g**m + c * m`` if ``g == 1``).

Percentile paths use the nearest-rank method on the sorted path values (no interpolation).
The probability of reaching the target is the share of paths whose final value is at least
the target. Money is quantised half-even to cents at the output boundary only.

This is a projection of the past return distribution, not a forecast. Taxes, fees,
inflation and currency effects are not modelled; the result says so (``not_modelled``).
Too little history stops the run (``insufficient_history``): no returns are invented.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

BLOCK_DAYS = 21
MIN_RETURNS = 252
PERCENTILES = (5, 25, 50, 75, 95)
NOT_MODELLED = ["taxes", "fees", "inflation"]
CENTS = Decimal("0.01")


def block_factors(returns: Sequence[Decimal], block: int = BLOCK_DAYS) -> list[Decimal]:
    """Growth factor of every overlapping ``block``-day window of ``returns``."""
    factors = []
    for start in range(len(returns) - block + 1):
        g = Decimal(1)
        for r in returns[start : start + block]:
            g *= 1 + r
        factors.append(g)
    return factors


def _cents(v: Decimal) -> str:
    return str(v.quantize(CENTS, rounding=ROUND_HALF_EVEN))


def _rank(sorted_values: Sequence[Decimal], pct: int) -> Decimal:
    return sorted_values[max(math.ceil(pct * len(sorted_values) / 100) - 1, 0)]


def project(
    returns: Sequence[Decimal],
    *,
    start_value: Decimal,
    monthly_contribution: Decimal,
    years: int,
    target: Decimal,
    seed: int = 0,
    paths: int = 1000,
    min_returns: int = MIN_RETURNS,
) -> dict[str, Any]:
    """Percentile paths (monthly, month 0 = today) and the probability of reaching ``target``."""
    if len(returns) < max(min_returns, BLOCK_DAYS):
        return {"status": "insufficient_history", "returns": len(returns), "required": min_returns}
    factors = block_factors(returns)
    rng = random.Random(seed)
    months = years * 12
    values = [start_value] * paths
    columns = [list(values)]
    for _ in range(months):
        values = [v * rng.choice(factors) + monthly_contribution for v in values]
        columns.append(values)
    ordered = [sorted(col) for col in columns]
    hits = sum(1 for v in values if v >= target)
    return {
        "status": "ok",
        "months": months,
        "paths": paths,
        "seed": seed,
        "block_days": BLOCK_DAYS,
        "returns": len(returns),
        "percentiles": {str(p): [_cents(_rank(col, p)) for col in ordered] for p in PERCENTILES},
        "probability": str(Decimal(hits) / paths),
        "target": _cents(target),
        "not_modelled": NOT_MODELLED,
    }
