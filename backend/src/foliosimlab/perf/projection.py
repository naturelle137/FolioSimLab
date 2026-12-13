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

Withdrawals: with ``monthly_withdrawal`` ``w > 0`` the contribution is paid in months
``1..withdrawal_start_month`` and from month ``withdrawal_start_month + 1`` on ``V <- V * g - w``
(``w`` grows by ``indexation`` % p.a. after every 12 withdrawal months). A path whose value
cannot pay the withdrawal (``V * g - w <= 0``) is depleted: value 0 from then on, the month is
recorded. Success probability = share of paths never depleted within the horizon; the depletion
months use the nearest-rank method, "beyond the horizon" is ``None``. For a constant return the
result is the annuity form ``V0 * g**m - w * (g**m - 1) / (g - 1)``; for zero return the
depletion month is exactly ``V0 / w``.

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
DEPLETION_PERCENTILES = (5, 25, 50)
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


def _rank_int(sorted_values: Sequence[int], pct: int) -> int:
    return sorted_values[max(math.ceil(pct * len(sorted_values) / 100) - 1, 0)]


def project(
    returns: Sequence[Decimal],
    *,
    start_value: Decimal,
    monthly_contribution: Decimal,
    years: int,
    target: Decimal,
    monthly_withdrawal: Decimal = Decimal(0),
    withdrawal_start_month: int = 0,
    indexation: Decimal = Decimal(0),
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
    depleted: list[int | None] = [None] * paths
    step = Decimal(1) + indexation / 100
    for m in range(1, months + 1):
        draws = [rng.choice(factors) for _ in range(paths)]
        if monthly_withdrawal > 0 and m > withdrawal_start_month:
            w = monthly_withdrawal * step ** ((m - withdrawal_start_month - 1) // 12)
            values = [
                v * g - w if depleted[i] is None else v
                for i, (v, g) in enumerate(zip(values, draws, strict=True))
            ]
            for i, v in enumerate(values):
                if depleted[i] is None and v <= 0:
                    depleted[i], values[i] = m, Decimal(0)
        else:
            values = [v * g + monthly_contribution for v, g in zip(values, draws, strict=True)]
        columns.append(values)
    ordered = [sorted(col) for col in columns]
    months_left = sorted(d if d is not None else months + 1 for d in depleted)
    ranks = {str(p): _rank_int(months_left, p) for p in DEPLETION_PERCENTILES}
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
        "success_probability": str(Decimal(sum(d is None for d in depleted)) / paths),
        "depletion_month": {k: (v if v <= months else None) for k, v in ranks.items()},
        "monthly_withdrawal": _cents(monthly_withdrawal),
        "withdrawal_start_month": withdrawal_start_month,
        "indexation": str(indexation),
        "not_modelled": NOT_MODELLED,
    }
