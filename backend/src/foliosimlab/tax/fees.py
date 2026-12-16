"""Configurable broker fee profiles.

The shipped profiles are *examples with invented values*; they are not the
prices of any real broker.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from foliosimlab.core.money import round_cents


@dataclass(frozen=True, slots=True)
class FeeProfile:
    name: str
    flat: Decimal = Decimal("0")  # per order
    percent: Decimal = Decimal("0")  # of order value, e.g. 0.0025 = 0.25 %
    minimum: Decimal = Decimal("0")
    maximum: Decimal | None = None
    savings_plan_flat: Decimal = Decimal("0")
    savings_plan_percent: Decimal = Decimal("0")
    free_savings_plans: bool = False
    is_example: bool = True

    def fee(self, order_value: Decimal, *, savings_plan: bool = False) -> Decimal:
        """Fee for one order of ``order_value`` (positive), in cents (half-even)."""
        if order_value < 0:
            raise ValueError("order_value must not be negative")
        if savings_plan:
            if self.free_savings_plans:
                return Decimal("0.00")
            return round_cents(self.savings_plan_flat + order_value * self.savings_plan_percent)
        fee = max(self.flat + order_value * self.percent, self.minimum)
        if self.maximum is not None:
            fee = min(fee, self.maximum)
        return round_cents(fee)

    def to_dict(self) -> dict[str, Any]:
        """JSON form (Decimals as strings) for snapshotting into a stored portfolio config."""
        return {
            "name": self.name, "flat": str(self.flat), "percent": str(self.percent),
            "minimum": str(self.minimum),
            "maximum": None if self.maximum is None else str(self.maximum),
            "savings_plan_flat": str(self.savings_plan_flat),
            "savings_plan_percent": str(self.savings_plan_percent),
            "free_savings_plans": self.free_savings_plans, "is_example": self.is_example,
        }  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FeeProfile:
        return cls(
            name=d["name"], flat=Decimal(d["flat"]), percent=Decimal(d["percent"]),
            minimum=Decimal(d["minimum"]),
            maximum=None if d.get("maximum") is None else Decimal(d["maximum"]),
            savings_plan_flat=Decimal(d["savings_plan_flat"]),
            savings_plan_percent=Decimal(d["savings_plan_percent"]),
            free_savings_plans=bool(d["free_savings_plans"]),
            is_example=bool(d.get("is_example", False)),
        )  # fmt: skip


EXAMPLE_PROFILES: dict[str, FeeProfile] = {
    "neobroker": FeeProfile("Neobroker (example)", flat=Decimal("1.00"), free_savings_plans=True),
    "direktbank": FeeProfile(
        "Direktbank (example)",
        flat=Decimal("4.90"),
        percent=Decimal("0.0025"),
        minimum=Decimal("4.90"),
        maximum=Decimal("59.90"),
        savings_plan_percent=Decimal("0.015"),
    ),
    "filialbank": FeeProfile(
        "Filialbank (example)",
        percent=Decimal("0.0100"),
        minimum=Decimal("9.90"),
        savings_plan_flat=Decimal("1.50"),
        savings_plan_percent=Decimal("0.010"),
    ),
}
