"""Configurable broker fee profiles.

The shipped profiles are *examples with invented values*; they are not the
prices of any real broker.
"""

from dataclasses import dataclass
from decimal import Decimal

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
