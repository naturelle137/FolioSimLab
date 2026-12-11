"""Money: ``Decimal`` amount plus ISO 4217 currency code. Never float."""

from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

CENT = Decimal("0.01")
ROUNDING = ROUND_HALF_EVEN


def round_cents(value: Decimal) -> Decimal:
    """Round to two decimal places, half to even (the ledger's one explicit rule).

    Every currency is modelled with two minor-unit digits in v0.1; currencies
    with other exponents (e.g. JPY) are not modelled yet.
    """
    return value.quantize(CENT, rounding=ROUNDING)


@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal):
            raise TypeError("Money.amount must be Decimal")
        if not (len(self.currency) == 3 and self.currency.isalpha() and self.currency.isupper()):
            raise ValueError(f"invalid ISO currency code: {self.currency!r}")
        if not self.amount.is_finite():
            raise ValueError("Money.amount must be finite")

    def is_cent_exact(self) -> bool:
        return self.amount == round_cents(self.amount)

    def __add__(self, other: "Money") -> "Money":
        self._same(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: "Money") -> "Money":
        self._same(other)
        return Money(self.amount - other.amount, self.currency)

    def _same(self, other: "Money") -> None:
        if self.currency != other.currency:
            raise ValueError(f"currency mismatch: {self.currency} vs {other.currency}")
