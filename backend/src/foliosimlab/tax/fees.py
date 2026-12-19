"""Configurable broker fee profiles.

The shipped profiles are *examples with invented values*; they are not the
prices of any real broker.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from foliosimlab.core.money import round_cents

OPTIONAL_FIELDS = (
    "stock_savings_plan_flat",
    "stock_savings_plan_percent",
    "stock_reinvest_flat",
    "stock_reinvest_percent",
)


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
    # The three fields above price savings plans of ETFs and funds. Equities use them too
    # unless one of the two below is set (then the unset one counts as 0).
    stock_savings_plan_flat: Decimal | None = None
    stock_savings_plan_percent: Decimal | None = None
    venue_fee: Decimal = Decimal("0")  # trading venue, per single order (not on savings plans)
    # Own price for reinvesting an equity dividend; unset: a normal single order.
    stock_reinvest_flat: Decimal | None = None
    stock_reinvest_percent: Decimal | None = None

    def fee(
        self,
        order_value: Decimal,
        *,
        savings_plan: bool = False,
        stock: bool = False,
        reinvest: bool = False,
    ) -> Decimal:
        """Fee for one order of ``order_value`` (positive), in cents (half-even)."""
        if order_value < 0:
            raise ValueError("order_value must not be negative")
        zero = Decimal("0")
        if savings_plan:
            own = (self.stock_savings_plan_flat, self.stock_savings_plan_percent)
            if stock and own != (None, None):
                return round_cents((own[0] or zero) + order_value * (own[1] or zero))
            if self.free_savings_plans:
                return Decimal("0.00")
            return round_cents(self.savings_plan_flat + order_value * self.savings_plan_percent)
        drip = (self.stock_reinvest_flat, self.stock_reinvest_percent)
        if reinvest and stock and drip != (None, None):
            return round_cents((drip[0] or zero) + order_value * (drip[1] or zero))
        fee = max(self.flat + order_value * self.percent, self.minimum)
        if self.maximum is not None:
            fee = min(fee, self.maximum)
        return round_cents(fee + self.venue_fee)

    def to_dict(self) -> dict[str, Any]:
        """JSON form (Decimals as strings) for snapshotting into a stored portfolio config."""
        return {
            "name": self.name, "flat": str(self.flat), "percent": str(self.percent),
            "minimum": str(self.minimum),
            "maximum": None if self.maximum is None else str(self.maximum),
            "savings_plan_flat": str(self.savings_plan_flat),
            "savings_plan_percent": str(self.savings_plan_percent),
            "free_savings_plans": self.free_savings_plans, "is_example": self.is_example,
            # Omitted while unused: snapshots without these terms stay as they were.
            **({"venue_fee": str(self.venue_fee)} if self.venue_fee else {}),
            **{n: str(v) for n in OPTIONAL_FIELDS if (v := getattr(self, n)) is not None},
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
            venue_fee=Decimal(d.get("venue_fee", "0")),
            **{n: Decimal(d[n]) for n in OPTIONAL_FIELDS if d.get(n) is not None},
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
