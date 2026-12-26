"""Investor tax profile."""

from dataclasses import dataclass
from decimal import Decimal

from foliosimlab.tax.rules import CHURCH_TAX_RATES


@dataclass(frozen=True, slots=True)
class TaxProfile:
    church_tax_rate: Decimal = Decimal("0")  # none / 0.08 / 0.09
    joint: bool = False  # Zusammenveranlagung: doubled Sparer-Pauschbetrag
    freistellungsauftrag_share: Decimal = Decimal(
        "1"
    )  # share of the allowance given to this broker
    # Freistellungsauftrag here in EUR, confirmed for a year (#405): (year, amount). It holds from
    # that year on until the next entry (§ 44a Abs. 2 EStG: valid until revoked or changed).
    allowance_by_year: tuple[tuple[int, Decimal], ...] = ()

    def __post_init__(self) -> None:
        if self.church_tax_rate not in CHURCH_TAX_RATES:
            raise ValueError("church_tax_rate must be 0, 0.08 or 0.09")
        if not Decimal(0) <= self.freistellungsauftrag_share <= Decimal(1):
            raise ValueError("freistellungsauftrag_share must be within 0..1")
