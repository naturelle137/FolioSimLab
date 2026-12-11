"""Strategy interface seen by the simulation engine.

Strategies only *propose*; the engine applies the hard guardrails, executes,
and is the only writer of ledger events.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from typing import Any, Protocol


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
