"""Foreign dividend withholding-tax rules per source country (versioned rule data).

Only countries present in the starter universe are modelled. For each country
``withheld_rate`` is what the source state withholds from a dividend paid to a
German-resident private investor who has claimed the treaty benefit where one
exists, and ``treaty_rate`` is the maximum rate under the double taxation
agreement (DBA) with Germany, i.e. the upper bound of the creditable amount
(§ 32d Abs. 5 EStG). Tax withheld above the treaty rate is not creditable; the
refund claim at the source state is not modelled (flagged by the tax engine).
A country or year without an entry is "not modelled" (no guess).

Sources: BMF list of DBA in force ("Stand der DBA", bzst.de / bundesfinanzministerium.de)
and BZSt "Quellensteuer: Erstattung/Anrechnung ausländischer Steuern" overview.
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class WithholdingRule:
    country: str  # ISO 3166 alpha-2
    valid_from: int  # first tax year the rule applies
    withheld_rate: Decimal
    treaty_rate: Decimal
    source: str


WITHHOLDING_RULES: tuple[WithholdingRule, ...] = (
    WithholdingRule(
        "DE",
        2009,
        Decimal("0"),
        Decimal("0"),
        "Domestic dividend: Kapitalertragsteuer § 43 Abs. 1 Nr. 1 EStG, no foreign tax",
    ),
    WithholdingRule(
        "US",
        2009,
        Decimal("0.15"),
        Decimal("0.15"),
        "DBA USA Art. 10 Abs. 2 b (15 %); statutory 30 % (IRC § 1441) reduced to the treaty "
        "rate with a valid Form W-8BEN, which is assumed",
    ),
    WithholdingRule(
        "NL",
        2009,
        Decimal("0.15"),
        Decimal("0.15"),
        "Wet op de dividendbelasting 1965 Art. 1 (15 %); DBA Niederlande Art. 10 Abs. 2 (15 %)",
    ),
    WithholdingRule(
        "FR",
        2018,
        Decimal("0.128"),
        Decimal("0.15"),
        "CGI Art. 187 Abs. 1 (12.8 % for natural persons from 2018); "
        "DBA Frankreich Art. 9 Abs. 2 (15 %)",
    ),
    WithholdingRule(
        "CH",
        2009,
        Decimal("0.35"),
        Decimal("0.15"),
        "Verrechnungssteuergesetz Art. 13 Abs. 1 a (35 %); DBA Schweiz Art. 10 Abs. 2 (15 %), "
        "the excess over 15 % is reclaimable in Switzerland (not modelled)",
    ),
)


def rule_for(country: str | None, year: int) -> WithholdingRule | None:
    """Latest rule of ``country`` valid in ``year``; None if unknown (not modelled)."""
    if country is None:
        return None
    cands = [r for r in WITHHOLDING_RULES if r.country == country and r.valid_from <= year]
    return max(cands, key=lambda r: r.valid_from, default=None)
