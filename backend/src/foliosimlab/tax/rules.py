"""Versioned German tax rules per tax year (capital income, private investor).

Every constant cites its legal source. Years before 2009 are not modelled
(the Abgeltungsteuer applies to capital income from 2009). Years after the
last table entry reuse the latest rules and the engine flags that.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from foliosimlab.core.instruments import FundType

FIRST_YEAR = 2009
# Table runs through 2027. Review of tax year 2027 (checked 16 Dec 2026): § 32d Abs. 1 EStG
# (25 %), SolZG (5.5 %), § 20 Abs. 9 EStG (1000/2000 EUR, no sunset) and § 20 InvStG
# (30/15/60/80 %) are unchanged for 2027 in the current law text on gesetze-im-internet.de;
# no amendment affecting them was promulgated in the BGBl at that date (the government draft
# of the Einkommensteuerreformgesetz 2027 leaves them untouched and is not enacted law).
# Re-check when adding 2028. Basiszins 2027 is not yet published by the BMF (expected
# January 2027) and is deliberately absent from BASISZINS below.
LAST_TABLE_YEAR = 2027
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

# Vorabpauschale (§ 18 InvStG): Basisertrag = value at year start x 70 % x Basiszins
# (§ 18 Abs. 1 Satz 2 InvStG). The Basiszins is the BMF-published yield of federal
# securities on the first trading day of the year (§ 18 Abs. 4 InvStG). A value <= 0
# yields no Vorabpauschale (§ 18 Abs. 1 Satz 1 InvStG: Basisertrag cannot be negative).
BASISERTRAG_FACTOR = Decimal("0.7")  # § 18 Abs. 1 Satz 2 InvStG
BASISZINS: dict[int, Decimal] = {
    2018: Decimal("0.0087"),  # BMF letter of 4 Jan 2018 (BStBl I 2018, 249)
    2019: Decimal("0.0052"),  # BMF letter, Basiszins zum 2 Jan 2019
    2020: Decimal("0.0007"),  # BMF letter of 29 Jan 2020 (BStBl I 2020, 218)
    2021: Decimal("-0.0045"),  # BMF letter, Basiszins zum 4 Jan 2021 (negative: no Vorabpauschale)
    2022: Decimal("-0.0005"),  # BMF letter, Basiszins zum 3 Jan 2022 (negative: no Vorabpauschale)
    2023: Decimal("0.0255"),  # BMF letter of 4 Jan 2023 (BStBl I 2023, 178)
    2024: Decimal("0.0229"),  # BMF letter of 5 Jan 2024
    2025: Decimal("0.0253"),  # BMF letter of 10 Jan 2025 (BStBl I 2025, 273)
    2026: Decimal("0.0320"),  # BMF letter of 13 Jan 2026
}


# Date of the BMF letter that publishes the value (shown next to it in the UI).
BASISZINS_LETTER: dict[int, date] = {
    2018: date(2018, 1, 4),
    2020: date(2020, 1, 29),
    2023: date(2023, 1, 4),
    2024: date(2024, 1, 5),
    2025: date(2025, 1, 10),
    2026: date(2026, 1, 13),
}


def basiszins_for(year: int) -> Decimal | None:
    """Published Basiszins of ``year``; ``None`` where no BMF value is recorded."""
    return BASISZINS.get(year)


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
    # Sparer-Pauschbetrag: 801/1602 EUR until 2022, 1000/2000 EUR from 2023 (JStG 2022;
    # § 20 Abs. 9 EStG, unchanged for 2024-2027).
    if y <= 2022:
        return TaxYearRules(y, Decimal("801"), Decimal("1602"))
    return TaxYearRules(y, Decimal("1000"), Decimal("2000"))
