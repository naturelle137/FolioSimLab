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

Tax on withdrawals (``tax=WithdrawalTax(...)``, model ``gain_share``): per path the cost basis
``B`` is tracked (start: the portfolio's FIFO basis, contributions add to it). With the grown
value ``V`` a gross sale ``s`` realises the gain ``s * max(V - B, 0) / V`` and reduces ``B``
proportionally (``B <- B * (1 - s / V)``). The taxable fraction of a sale is
``h = max(V - B, 0) / V * (1 - tf)`` with the Teilfreistellung ``tf`` (§ 20 InvStG, weighted by
the current fund types). Of ``h * s`` the remaining Sparer-Pauschbetrag ``A`` of the calendar
year (§ 20 Abs. 9 EStG; full allowance at the start of every year, no year-to-date usage) is
free; the rest is taxed with ``tau = KapESt/(1 + KapESt*k) * (1 + Soli + k)`` (§ 32d Abs. 1
EStG, §§ 3-4 SolZG, KiSt rate ``k``; the same formula as ``tax/engine.py``). The sale is grossed
up so that the net withdrawal ``w`` is paid: ``s = w`` if ``h * w <= A``, else
``s = (w - tau * A) / (1 - tau * h)``. A path with ``s >= V`` is depleted. Losses (``V < B``) are
not carried over (``loss_pots_simplified``), the Vorabpauschale is ignored
(``vorabpauschale_not_modelled``) and years after the last rule table reuse the latest rules
(``rules_extrapolated``). Month ``m`` falls into the calendar year ``m`` months after the
start month. Without ``tax`` the results are unchanged.

This is a projection of the past return distribution, not a forecast. Taxes (unless the tax
model is on), fees, inflation and currency effects are not modelled; the result says so
(``not_modelled``).
Too little history stops the run (``insufficient_history``): no returns are invented.
The returns must be daily (``perf.metrics.is_daily``); the caller checks this and answers
``prices_not_daily`` otherwise, because a block of 21 weekly returns is not one month.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from foliosimlab.tax.profile import TaxProfile
from foliosimlab.tax.rules import LAST_TABLE_YEAR, rules_for

BLOCK_DAYS = 21
MIN_RETURNS = 252
PERCENTILES = (5, 25, 50, 75, 95)
DEPLETION_PERCENTILES = (5, 25, 50)
NOT_MODELLED = ["taxes", "fees", "inflation"]
CENTS = Decimal("0.01")
TAX_FLAGS = ["vorabpauschale_not_modelled", "loss_pots_simplified"]


@dataclass(frozen=True, slots=True)
class WithdrawalTax:
    """Inputs of the ``gain_share`` tax model (see module docstring)."""

    start_basis: Decimal  # FIFO cost basis of the portfolio today (cash counts at face value)
    teilfreistellung: Decimal  # value-weighted § 20 InvStG share of the current positions
    profile: TaxProfile
    start_year: int  # calendar year / month (1..12) of month 0
    start_month: int


def _year_of(tax: WithdrawalTax, m: int) -> int:
    return tax.start_year + (tax.start_month - 1 + m) // 12


def _tau(year: int, profile: TaxProfile) -> Decimal:
    """Rate on the taxable base: KapESt + Soli + KiSt (§ 32d EStG, SolZG; as tax/engine.py)."""
    r, k = rules_for(year), profile.church_tax_rate
    return r.kapest_rate / (1 + r.kapest_rate * k) * (1 + r.soli_rate + k)


def _allowance(year: int, profile: TaxProfile) -> Decimal:
    r = rules_for(year)  # § 20 Abs. 9 EStG
    full = r.pauschbetrag_joint if profile.joint else r.pauschbetrag_single
    confirmed = [a for y, a in sorted(profile.allowance_by_year) if y <= year]
    return min(confirmed[-1], full) if confirmed else full * profile.freistellungsauftrag_share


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
    tax: WithdrawalTax | None = None,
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
    basis = [tax.start_basis if tax else Decimal(0)] * paths
    paid = [Decimal(0)] * paths
    used = [Decimal(0)] * paths  # allowance used in the current calendar year
    step = Decimal(1) + indexation / 100
    for m in range(1, months + 1):
        draws = [rng.choice(factors) for _ in range(paths)]
        if monthly_withdrawal > 0 and m > withdrawal_start_month:
            w = monthly_withdrawal * step ** ((m - withdrawal_start_month - 1) // 12)
            if tax:
                year = _year_of(tax, m)
                if m == 1 or year != _year_of(tax, m - 1):
                    used = [Decimal(0)] * paths
                tau, allowance = _tau(year, tax.profile), _allowance(year, tax.profile)
            for i, g in enumerate(draws):
                if depleted[i] is not None:
                    continue
                v = values[i] * g
                if tax and v > 0:
                    h = max(v - basis[i], Decimal(0)) / v * (1 - tax.teilfreistellung)
                    free = allowance - used[i]
                    s = w if h * w <= free else (w - tau * free) / (1 - tau * h)
                    used[i] += min(h * s, free)
                    paid[i] += tau * max(h * s - free, Decimal(0))
                    basis[i] *= max(1 - s / v, Decimal(0))
                    v -= s
                else:
                    v -= w
                if v <= 0:
                    depleted[i], v = m, Decimal(0)
                values[i] = v
        else:
            values = [v * g + monthly_contribution for v, g in zip(values, draws, strict=True)]
            basis = [b + monthly_contribution for b in basis]
        columns.append(list(values))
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
        "tax_model": "gain_share" if tax else None,
        "not_modelled": [x for x in NOT_MODELLED if not (tax and x == "taxes")],
        **_tax_report(tax, years, withdrawal_start_month, paid),
    }


def _tax_report(
    tax: WithdrawalTax | None, years: int, start: int, paid: Sequence[Decimal]
) -> dict[str, Any]:
    if tax is None:
        return {}
    flags = list(TAX_FLAGS)
    if any(_year_of(tax, m) > LAST_TABLE_YEAR for m in range(start + 1, years * 12 + 1)):
        flags.append("rules_extrapolated")
    return {"tax_flags": flags, "tax_paid_median": _cents(_rank(sorted(paid), 50))}
