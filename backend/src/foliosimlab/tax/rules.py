"""Versioned German tax rules per tax year (capital income, private investor).

Every constant cites its legal source. Years before 2009 are not modelled
(the Abgeltungsteuer applies to capital income from 2009). Years after the
last table entry reuse the latest rules and the engine flags that.
"""

from dataclasses import dataclass
from decimal import Decimal

from foliosimlab.core.instruments import FundType

FIRST_YEAR = 2009
LAST_TABLE_YEAR = 2026
FUND_REGIME_FROM = 2018  # InvStG 2018: Teilfreistellung (§ 20) replaces the pre-2018 regime

KAPEST_RATE = Decimal("0.25")  # § 32d Abs. 1 Satz 1 EStG
SOLI_RATE = Decimal("0.055")  # §§ 3 Abs. 1 Nr. 5, 4 SolZG (5.5 % of the Kapitalertragsteuer)
CHURCH_TAX_RATES = (Decimal("0"), Decimal("0.08"), Decimal("0.09"))  # KiSt by Land (8 % BW/BY)

# Teilfreistellung: share of fund income that is tax free (§ 20 InvStG).
TEILFREISTELLUNG: dict[FundType, Decimal] = {
    FundType.EQUITY: Decimal("0.30"),  # § 20 Abs. 1 InvStG
    FundType.MIXED: Decimal("0.15"),  # § 20 Abs. 2 InvStG
    FundType.REAL_ESTATE: Decimal("0.60"),  # § 20 Abs. 3 Satz 1 InvStG
    FundType.REAL_ESTATE_FOREIGN: Decimal("0.80"),  # § 20 Abs. 3 Satz 2 InvStG
    FundType.OTHER: Decimal("0"),
}


@dataclass(frozen=True, slots=True)
class TaxYearRules:
    year: int
    pauschbetrag_single: Decimal  # § 20 Abs. 9 EStG
    pauschbetrag_joint: Decimal  # § 20 Abs. 9 Satz 2 EStG
    kapest_rate: Decimal = KAPEST_RATE
    soli_rate: Decimal = SOLI_RATE

    @property
    def fund_regime_2018(self) -> bool:
        return self.year >= FUND_REGIME_FROM


class TaxYearNotModelled(ValueError):
    """The year predates the Abgeltungsteuer (2009) and is not modelled."""


def rules_for(year: int) -> TaxYearRules:
    """Rules for ``year``; years beyond the table return the latest rules
    (callers compare ``rules.year != year`` to detect extrapolation)."""
    if year < FIRST_YEAR:
        raise TaxYearNotModelled(f"tax year {year} predates the Abgeltungsteuer (2009)")
    y = min(year, LAST_TABLE_YEAR)
    # Sparer-Pauschbetrag: 801/1602 EUR until 2022, 1000/2000 EUR from 2023 (JStG 2022).
    if y <= 2022:
        return TaxYearRules(y, Decimal("801"), Decimal("1602"))
    return TaxYearRules(y, Decimal("1000"), Decimal("2000"))
