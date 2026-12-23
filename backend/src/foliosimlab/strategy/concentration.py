"""Concentration proposal: redirect savings plans first, sell only as the second option.

Basis: no statutory rule. The default threshold of 20 % of the invested value in one position is
a common diversification rule of thumb (a user setting, not a recommendation of the law); the
weights come from ``perf.risk`` (shares of the summed market value of all held positions, cash
excluded, fund look-through where holdings are imported).

Redirecting future savings-plan instalments is a pure cashflow change: no sale, hence no tax and
no fee (§ 20 Abs. 2 EStG taxes only a disposal). The months until the weight is at or below the
threshold assume the *current* amounts, constant prices and that the redirected money goes to
positions without exposure to the dominating one; they are an illustration, not a forecast.
The optional sale uses the tax engine (FIFO, § 20 Abs. 4 Satz 7 EStG; fund exemptions,
§ 20 InvStG; Sparer-Pauschbetrag, § 20 Abs. 9 EStG); a case it cannot model raises
``TaxNotModelled`` and is shown as "nicht modelliert". Simulation, never investment advice.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal

from foliosimlab.sim.config import SavingsPlan

CENT = Decimal("0.01")
QUANTUM = Decimal("0.000000000001")
MAX_MONTHS = 600  # beyond 50 years the answer is "not reached"


@dataclass(frozen=True)
class Move:
    plan_id: str
    instrument_id: str
    old_amount: Decimal
    new_amount: Decimal


def active_plans(plans: Sequence[SavingsPlan], year: int, month: int) -> list[SavingsPlan]:
    return [p for p in plans if p.pays_in(year, month)]


def redirect(
    plans: Sequence[SavingsPlan], affected: set[str], year: int, month: int
) -> list[Move] | None:
    """New split of the monthly amounts: plans into ``affected`` instruments are moved pro rata
    to the other active plans (cents rounded down, the largest plan takes the rest).

    ``None``: nothing to redirect or no other plan to receive the money.
    """
    active = active_plans(plans, year, month)
    moved = [p for p in active if p.instrument_id in affected]
    keep = [p for p in active if p.instrument_id not in affected]
    if not moved or not keep:
        return None
    pool = sum((p.amount for p in moved), Decimal(0))
    base = sum((p.amount for p in keep), Decimal(0))
    shares = {p.id: (pool * p.amount / base).quantize(CENT, ROUND_DOWN) for p in keep}
    largest = max(keep, key=lambda p: (p.amount, p.id))
    shares[largest.id] += pool - sum(shares.values(), Decimal(0))
    out = [Move(p.id, p.instrument_id, p.amount, Decimal(0)) for p in moved]
    out += [Move(p.id, p.instrument_id, p.amount, p.amount + shares[p.id]) for p in keep]
    return out


def months_until_below(
    exposure: Decimal, total: Decimal, monthly: Decimal, threshold: Decimal
) -> int | None:
    """Whole months of ``monthly`` fresh money (not into the exposure) until
    ``exposure / total <= threshold``; ``None`` when never or beyond ``MAX_MONTHS``."""
    if total <= 0 or not 0 < threshold < 1:
        return None
    if exposure / total <= threshold:
        return 0
    if monthly <= 0:
        return None
    months = int(((exposure / threshold - total) / monthly).to_integral_value(ROUND_CEILING))
    return months if months <= MAX_MONTHS else None


def sale_value_to_threshold(exposure: Decimal, total: Decimal, threshold: Decimal) -> Decimal:
    """Value ``x`` to sell so that ``(exposure - x) / (total - x) <= threshold``."""
    if exposure / total <= threshold:
        return Decimal(0)
    return (exposure - threshold * total) / (1 - threshold)


def sale_quantity(value: Decimal, price: Decimal, held: Decimal) -> Decimal:
    """Shares for ``value`` (rounded up to the ledger's 12 places, capped at the holding)."""
    return min((value / price).quantize(QUANTUM, ROUND_CEILING), held)


def months_without_redirect(
    exposure: Decimal, total: Decimal, into_exposure: Decimal, monthly: Decimal, threshold: Decimal
) -> int | None:
    """The same if the plans stay as they are: ``into_exposure`` of the ``monthly`` amount keeps
    feeding the dominating position. ``None``: never or beyond ``MAX_MONTHS``."""
    if exposure / total <= threshold:
        return 0
    slope = threshold * monthly - into_exposure  # weight falls only if fresh money dilutes
    if slope <= 0:
        return None
    months = int(((exposure - threshold * total) / slope).to_integral_value(ROUND_CEILING))
    return months if months <= MAX_MONTHS else None
