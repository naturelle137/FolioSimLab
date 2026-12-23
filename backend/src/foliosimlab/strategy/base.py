"""Strategy interface seen by the simulation engine.

Strategies only *propose*; the engine applies the hard guardrails, executes,
and is the only writer of ledger events.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from typing import Any, Protocol

CENT = Decimal("0.01")
# Defaults of the strategy keys ``min_order`` (base currency) and ``deploy_threshold`` (share).
MIN_ORDER = Decimal(1)
DEPLOY_THRESHOLD = Decimal("0.01")


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"  # explicit "do nothing" proposal; carries a rationale, never executes


@dataclass(frozen=True, slots=True)
class Proposal:
    """BUY: spend ``amount`` (base currency, fees included). SELL: sell ``quantity``."""

    instrument_id: str
    side: Side
    amount: Decimal | None = None
    quantity: Decimal | None = None
    rationale: str = ""
    savings_plan: bool = False  # order is funded by a savings instalment (fee profile)
    # BUY only: this fraction of the cash left after the sales earlier in the same list
    # (cents rounded down) instead of ``amount``; the engine resolves it (``switch``).
    share: Decimal | None = None


@dataclass(frozen=True, slots=True)
class StepContext:
    day: date
    cash: Decimal  # base currency
    savings_today: Decimal  # instalment deposited today (0 if none)
    positions: dict[str, Decimal]
    values: dict[str, Decimal]  # position value per instrument at the latest known price
    prices: dict[str, Decimal | None]  # raw close of ``day``; None: no bar today (stale/missing)
    prev_day: date | None = None  # previous clock day of the portfolio (None: first step)
    kinds: dict[str, str] = field(default_factory=dict)  # instrument id -> "stock" | "etf"
    cost_basis: dict[str, Decimal] = field(default_factory=dict)  # open FIFO lots' cost
    # Point-in-time closes (split-adjusted, up to and including ``day``), oldest first.
    history: Callable[[str], list[tuple[date, Decimal]]] = lambda _iid: []  # noqa: E731
    # False: a day simulated before #242, replayed with one order per buy (:func:`split_savings`).
    split_orders: bool = True
    locked: frozenset[str] = frozenset()  # held positions marked not tradable


@dataclass(frozen=True, slots=True)
class Explanation:
    """Why a strategy acted (or held): becomes the strategy decision record.

    ``rationale_key`` is an i18n key (``strategy.<kind>.<case>``); ``params`` fill its
    placeholders. Values must be JSON-able after ``str()`` of Decimals/dates.
    """

    rationale_key: str
    params: dict[str, Any] = field(default_factory=dict)
    inputs: dict[str, Any] = field(default_factory=dict)  # summary of what was observed
    alternatives: list[dict[str, Any]] = field(default_factory=list)  # considered, not chosen


class Strategy(Protocol):
    """``StrategyAgent``: observe the day, propose orders, explain the choice.

    The engine calls ``observe`` → ``propose`` → ``explain`` once per clock day.
    ``explain`` returns ``None`` on days the strategy has nothing to decide.
    Strategies never see guardrails and never write events.
    """

    @property
    def ref(self) -> str: ...

    def observe(self, ctx: StepContext) -> None: ...

    def propose(self) -> list[Proposal]: ...

    def explain(self) -> Explanation | None: ...


class StrategyBase:
    """Stores the observed context; ``explain`` defaults to no decision record."""

    ref = ""

    def observe(self, ctx: StepContext) -> None:
        self.ctx = ctx

    def propose(self) -> list[Proposal]:
        return []

    def explain(self) -> Explanation | None:
        return None


class HoldStrategy(StrategyBase):
    """Never trades; cash just accumulates."""

    ref = "hold@1"

    def propose(self) -> list[Proposal]:
        return []


def split_savings(
    buys: list[Proposal],
    ctx: StepContext,
    min_order: Decimal = MIN_ORDER,
    deploy_threshold: Decimal = DEPLOY_THRESHOLD,
) -> list[Proposal]:
    """The orders for the planned ``buys``: savings-plan part and normal part, shared by all.

    At most ``ctx.savings_today`` (the instalments booked today) runs under savings-plan
    conditions, spread over the buys in proportion to their amounts. The rest is a normal
    order; it is placed only if the day's total of it reaches both ``min_order`` and
    ``deploy_threshold`` of the portfolio value, otherwise it stays in cash (also on days
    without an instalment, so that no leftover pays a minimum fee). Parts below
    ``min_order`` are not ordered separately.

    Days before the portfolio's ``order_rules_from`` keep the earlier rule (no split, no
    threshold; every order runs as savings plan on a day with an instalment).
    """
    if not ctx.split_orders:
        return [replace(p, savings_plan=ctx.savings_today > 0) for p in buys]
    planned = sum((p.amount or Decimal(0) for p in buys), Decimal(0))
    if planned <= 0:
        return []
    instalment = min(ctx.savings_today, planned)
    total = ctx.cash + sum(ctx.values.values(), Decimal(0))
    invest_other = planned - instalment >= max(min_order, deploy_threshold * total)
    out: list[Proposal] = []
    for p in buys:
        amount = p.amount or Decimal(0)
        plan = (instalment * amount / planned).quantize(CENT, rounding=ROUND_DOWN)
        if plan < min_order:
            plan = Decimal(0)
        if plan:
            out.append(replace(p, amount=plan, savings_plan=True))
        if invest_other and amount - plan >= min_order:
            out.append(replace(p, amount=amount - plan, savings_plan=False))
    return out


class TargetWeightsStrategy(StrategyBase):
    """Invests idle cash towards fixed target weights (buy-only, never sells)."""

    def __init__(self, weights: dict[str, Decimal]) -> None:
        if not weights or any(w <= 0 for w in weights.values()) or sum(weights.values()) > 1:
            raise ValueError("weights must be positive and sum to at most 1")
        self.weights = dict(sorted(weights.items()))
        self.ref = "target_weights@1"

    def propose(self) -> list[Proposal]:
        ctx = self.ctx
        if ctx.cash <= 0:
            return []
        total = ctx.cash + sum(ctx.values.values(), Decimal(0))
        deficits = {
            i: max(w * total - ctx.values.get(i, Decimal(0)), Decimal(0))
            for i, w in self.weights.items()
        }
        need = sum(deficits.values(), Decimal(0))
        if need <= 0:
            return []
        scale = min(Decimal(1), ctx.cash / need)
        out: list[Proposal] = []
        for i, d in deficits.items():
            amount = (d * scale).quantize(CENT, rounding=ROUND_DOWN)
            if amount > 0:
                out.append(
                    Proposal(
                        i,
                        Side.BUY,
                        amount=amount,
                        rationale=f"target weight {self.weights[i]}",
                    )
                )
        # No ``min_order`` / ``deploy_threshold`` keys in this spec: the defaults apply.
        return split_savings([p for p in out if p.instrument_id not in ctx.locked], ctx)


class SwitchStrategy(TargetWeightsStrategy):
    """Switch the whole depot into ``weights`` on the first day, then invest cash towards them.

    On the portfolio's first step every tradable position outside ``weights`` is sold (the
    engine books fee, FIFO tax and Teilfreistellung of each sale as for any sale); the cash
    left after fees and taxes is bought into ``weights`` pro rata. Positions marked not
    tradable stay (they cannot be sold). Later days behave like ``target_weights``: new money
    is invested towards the weights, nothing is sold. The weights must sum to 1.
    """

    def __init__(self, weights: dict[str, Decimal]) -> None:
        super().__init__(weights)
        if sum(weights.values()) != 1:
            raise ValueError("switch weights must sum to 1")
        self.ref = "switch@1"
        self._first = False

    def observe(self, ctx: StepContext) -> None:
        super().observe(ctx)
        self._first = ctx.prev_day is None and any(
            iid not in self.weights and iid not in ctx.locked and qty > 0
            for iid, qty in ctx.positions.items()
        )

    def propose(self) -> list[Proposal]:
        if not self._first:
            return super().propose()
        ctx = self.ctx
        sells = [
            Proposal(iid, Side.SELL, quantity=qty, rationale="switch to target")
            for iid, qty in sorted(ctx.positions.items())
            if iid not in self.weights and iid not in ctx.locked and qty > 0
        ]
        buys = [
            Proposal(iid, Side.BUY, share=w, rationale="switch to target")
            for iid, w in self.weights.items()
            if iid not in ctx.locked
        ]
        return [*sells, *buys]

    def explain(self) -> Explanation | None:
        if not self._first:
            return None
        return Explanation(
            "strategy.switch.day_one",
            {"targets": ", ".join(self.weights)},
            {"sold": sorted(i for i in self.ctx.positions if i not in self.weights)},
            [],
        )


class RebalanceStrategy(TargetWeightsStrategy):
    """Threshold rebalancing towards fixed ``weights`` (sums to 1) of the tradable holdings.

    On a day on which any weighted instrument is more than ``band`` (absolute share of the
    weighted holdings plus cash) off its target, the excess of the overweight positions is sold
    (the engine books fee, FIFO tax and Teilfreistellung of each sale) and the cash left after
    fees and taxes is bought into the underweight ones in proportion to their deficits. Within
    the band, new money is invested towards the weights and nothing is sold. A day on which a
    weighted instrument has no price rebalances nothing (no price is invented). Positions
    outside ``weights`` and positions marked not tradable stay untouched.
    """

    def __init__(self, weights: dict[str, Decimal], band: Decimal = Decimal("0.05")) -> None:
        super().__init__(weights)
        if sum(weights.values()) != 1:
            raise ValueError("rebalance weights must sum to 1")
        if not Decimal(0) < band < Decimal(1):
            raise ValueError("band must be within (0, 1)")
        self.band = band
        self.ref = "rebalance@1"
        self._why: Explanation | None = None

    def observe(self, ctx: StepContext) -> None:
        super().observe(ctx)
        self._why = None

    def propose(self) -> list[Proposal]:
        ctx = self.ctx
        self._why = None
        ids = [i for i in self.weights if i not in ctx.locked]
        if not ids or any(ctx.prices.get(i) is None for i in ids):
            return super().propose()
        base = ctx.cash + sum((ctx.values.get(i, Decimal(0)) for i in ids), Decimal(0))
        if base <= 0:
            return []
        value = {i: ctx.values.get(i, Decimal(0)) for i in ids}
        if all(abs(value[i] / base - self.weights[i]) <= self.band for i in ids):
            return super().propose()
        sells: list[Proposal] = []
        after = dict(value)
        for i in ids:
            excess = value[i] - self.weights[i] * base
            price = ctx.prices[i]
            assert price is not None
            if excess <= 0 or value[i] / base - self.weights[i] <= 0:
                continue
            qty = min((excess / price).quantize(QUANTITY, rounding=ROUND_DOWN),
                      ctx.positions.get(i, Decimal(0)))  # fmt: skip
            if qty > 0:
                sells.append(Proposal(i, Side.SELL, quantity=qty, rationale="rebalance to target"))
                after[i] = value[i] - qty * price
        deficits = {i: self.weights[i] * base - after[i] for i in ids}
        deficits = {i: d for i, d in deficits.items() if d > 0}
        need = sum(deficits.values(), Decimal(0))
        buys = [
            Proposal(i, Side.BUY, share=d / need, rationale="rebalance to target")
            for i, d in sorted(deficits.items())
        ] if need > 0 else []  # fmt: skip
        if not sells and not buys:
            return []
        self._why = Explanation(
            "strategy.rebalance.threshold",
            {"band": self.band},
            {"weights": {i: value[i] / base for i in ids}, "targets": self.weights},
            [],
        )
        return [*sells, *buys]

    def explain(self) -> Explanation | None:
        return self._why


QUANTITY = Decimal("0.000001")
