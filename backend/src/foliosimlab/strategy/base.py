"""Strategy interface seen by the simulation engine.

Strategies only *propose*; the engine applies the hard guardrails, executes,
and is the only writer of ledger events.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from typing import Any, Protocol


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True, slots=True)
class Proposal:
    """BUY: spend ``amount`` (base currency, fees included). SELL: sell ``quantity``."""

    instrument_id: str
    side: Side
    amount: Decimal | None = None
    quantity: Decimal | None = None
    rationale: str = ""
    savings_plan: bool = False  # order is funded by a savings instalment (fee profile)


@dataclass(frozen=True, slots=True)
class StepContext:
    day: date
    cash: Decimal  # base currency
    savings_today: Decimal  # instalment deposited today (0 if none)
    positions: dict[str, Decimal]
    values: dict[str, Decimal]  # position value per instrument at the latest known price
    prices: dict[str, Decimal | None]  # raw close of ``day``; None: no bar today (stale/missing)


class Strategy(Protocol):
    @property
    def ref(self) -> str: ...

    def propose(self, ctx: StepContext) -> list[Proposal]: ...


class HoldStrategy:
    """Never trades; cash just accumulates."""

    ref = "hold@1"

    def propose(self, ctx: StepContext) -> list[Proposal]:
        return []


class TargetWeightsStrategy:
    """Invests idle cash towards fixed target weights (buy-only, never sells)."""

    def __init__(self, weights: dict[str, Decimal]) -> None:
        if not weights or any(w <= 0 for w in weights.values()) or sum(weights.values()) > 1:
            raise ValueError("weights must be positive and sum to at most 1")
        self.weights = dict(sorted(weights.items()))
        self.ref = "target_weights@1"

    def propose(self, ctx: StepContext) -> list[Proposal]:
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
            amount = (d * scale).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
            if amount > 0:
                out.append(
                    Proposal(
                        i,
                        Side.BUY,
                        amount=amount,
                        rationale=f"target weight {self.weights[i]}",
                        savings_plan=ctx.savings_today > 0,
                    )
                )
        return out


def make_strategy(spec: dict[str, Any]) -> Strategy:
    kind = spec.get("kind")
    if kind == "hold":
        return HoldStrategy()
    if kind == "target_weights":
        return TargetWeightsStrategy({k: Decimal(str(v)) for k, v in spec["weights"].items()})
    raise ValueError(f"unknown strategy kind {kind!r}")
