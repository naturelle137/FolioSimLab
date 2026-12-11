"""Portfolio setup for the simulation engine (stored as JSON next to the portfolio)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

from foliosimlab.tax.fees import EXAMPLE_PROFILES
from foliosimlab.tax.profile import TaxProfile


class SimNotModelled(ValueError):
    """A requested setup the engine does not model; it never approximates silently."""


class DividendMode(StrEnum):
    REINVEST = "reinvest"  # whole net dividend is bought back into the same instrument
    PAYOUT = "payout"  # net dividend leaves the portfolio as a Withdrawal
    SPLIT = "split"  # ``reinvest_share`` reinvested, the rest paid out


class Execution(StrEnum):
    CLOSE = "close"  # raw close of the decision day
    NEXT_OPEN = "next_open"  # needs open prices; bars carry only closes (not modelled)


@dataclass(frozen=True, slots=True)
class SimConfig:
    instruments: tuple[str, ...]  # price universe; the clock is the union of their bar days
    start_date: date
    start_capital: Decimal
    savings_amount: Decimal = Decimal("0")  # per month, base currency
    savings_day: int = 1  # day of month; clamped to the month end, next trading day if closed
    dividend_mode: DividendMode = DividendMode.REINVEST
    reinvest_share: Decimal = Decimal("1")  # only used by DividendMode.SPLIT
    broker_profile: str = "neobroker"
    church_tax_rate: Decimal = Decimal("0")
    joint: bool = False
    freistellungsauftrag_share: Decimal = Decimal("1")
    execution: Execution = Execution.CLOSE
    strategy: dict[str, Any] = field(default_factory=lambda: {"kind": "hold"})
    max_position_weight: Decimal | None = None  # hard guardrail on buys, e.g. 0.5

    def __post_init__(self) -> None:
        if not self.instruments:
            raise ValueError("instruments must not be empty")
        if self.start_capital < 0 or self.savings_amount < 0:
            raise ValueError("start_capital and savings_amount must not be negative")
        if not 1 <= self.savings_day <= 31:
            raise ValueError("savings_day must be within 1..31")
        if not Decimal(0) <= self.reinvest_share <= Decimal(1):
            raise ValueError("reinvest_share must be within 0..1")
        if self.broker_profile not in EXAMPLE_PROFILES:
            raise ValueError(f"unknown broker profile {self.broker_profile!r}")
        if self.max_position_weight is not None and not (
            Decimal(0) < self.max_position_weight <= Decimal(1)
        ):
            raise ValueError("max_position_weight must be within (0, 1]")
        if self.execution is not Execution.CLOSE:
            raise SimNotModelled("execution at the next open needs open prices (not modelled)")
        self.tax_profile()  # validates the tax fields

    def tax_profile(self) -> TaxProfile:
        return TaxProfile(self.church_tax_rate, self.joint, self.freistellungsauftrag_share)

    def to_dict(self) -> dict[str, Any]:
        return {
            "instruments": list(self.instruments),
            "start_date": self.start_date.isoformat(),
            "start_capital": str(self.start_capital),
            "savings_amount": str(self.savings_amount),
            "savings_day": self.savings_day,
            "dividend_mode": self.dividend_mode.value,
            "reinvest_share": str(self.reinvest_share),
            "broker_profile": self.broker_profile,
            "church_tax_rate": str(self.church_tax_rate),
            "joint": self.joint,
            "freistellungsauftrag_share": str(self.freistellungsauftrag_share),
            "execution": self.execution.value,
            "strategy": self.strategy,
            "max_position_weight": (
                None if self.max_position_weight is None else str(self.max_position_weight)
            ),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SimConfig:
        mpw = d.get("max_position_weight")
        return cls(
            instruments=tuple(d["instruments"]),
            start_date=date.fromisoformat(d["start_date"]),
            start_capital=Decimal(d["start_capital"]),
            savings_amount=Decimal(d["savings_amount"]),
            savings_day=int(d["savings_day"]),
            dividend_mode=DividendMode(d["dividend_mode"]),
            reinvest_share=Decimal(d["reinvest_share"]),
            broker_profile=d["broker_profile"],
            church_tax_rate=Decimal(d["church_tax_rate"]),
            joint=bool(d["joint"]),
            freistellungsauftrag_share=Decimal(d["freistellungsauftrag_share"]),
            execution=Execution(d["execution"]),
            strategy=dict(d["strategy"]),
            max_position_weight=None if mpw is None else Decimal(mpw),
        )
