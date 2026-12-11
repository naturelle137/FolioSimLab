"""Vorabpauschale golden tests (§§ 18-20 InvStG); expected numbers are hand-computed.

Basiszins: 2023 = 2.55 % -> Basisertrag rate 0.7 * 2.55 % = 1.785 %.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from foliosimlab.core.events import DividendPaid, LedgerEvent
from foliosimlab.core.money import Money
from foliosimlab.tax import engine as E
from foliosimlab.tax.engine import TaxNotModelled
from foliosimlab.tax.profile import TaxProfile
from foliosimlab.tax.rules import basiszins_for
from test_tax import Feed, amounts

NO_ALLOWANCE = TaxProfile(freistellungsauftrag_share=D(0))


def feed(start: int, end: int, profile: TaxProfile | None = None) -> Feed:
    """Every fund costs ``start`` at the beginning and ``end`` at the end of every year."""
    return Feed(profile, lambda iid, year: (D(start), D(end)))


def year_start(f: Feed, year: int) -> list[LedgerEvent]:
    return f.engine.start_day(date(year, 1, 2))


def test_basiszins_table() -> None:
    assert basiszins_for(2018) == D("0.0087") and basiszins_for(2026) == D("0.0320")
    assert basiszins_for(2021) == D("-0.0045") and basiszins_for(2022) == D("-0.0005")
    assert basiszins_for(2017) is None and basiszins_for(2040) is None


def test_full_year_equity_fund_with_teilfreistellung() -> None:
    f = feed(200, 220, NO_ALLOWANCE)
    f.buy("EQ", 10, 200, 2022, 6)
    # Basisertrag = 10 * 200 * 0.7 * 2.55 % = 35.70; gain 200 -> Vorabpauschale 35.70
    # Teilfreistellung 30 % -> 24.99 taxable; KapESt 6.2475 -> 6.25; Soli 0.34375 -> 0.34
    ev = year_start(f, 2024)
    assert amounts(ev) == [("TaxPaid", "kapest", D("6.25")), ("TaxPaid", "soli", D("0.34"))]
    assert f.summ().other_income == D("24.99")
    assert not f.engine.flags_with(E.VORABPAUSCHALE)
    assert year_start(f, 2024) == []  # idempotent


def test_settlement_triggered_by_first_event_of_the_year() -> None:
    f = feed(200, 220)
    f.buy("OT", 10, 200, 2022, 6)  # fund without Teilfreistellung
    f.buy("S", 1, 100, 2024, 1)
    assert f.summ().other_income == D("35.70")


def test_mid_year_purchase_in_twelfths() -> None:
    f = feed(200, 220)
    f.buy("EQ", 12, 200, 2023, 4)
    # Basisertrag 12 * 200 * 0.7 * 2.55 % = 42.84; April -> 3 full months missing: 9/12
    # (13 - 4 = 9 months held) -> 32.13; TF 30 % -> 22.491 -> 22.49
    year_start(f, 2024)
    assert f.summ().other_income == D("22.49")


def test_distribution_exceeding_basisertrag_gives_zero() -> None:
    f = feed(200, 220)
    f.buy("EQ", 10, 200, 2022, 6)
    f.go(
        DividendPaid, 2023, 7, instrument_id="EQ", gross=Money(D("50"), "EUR"),
        withholding=Money(D(0), "EUR"), net=Money(D("50"), "EUR"),
    )  # fmt: skip
    # distributions 50 > Basisertrag 35.70: min(35.70, 200 + 50) - 50 < 0 -> 0
    year_start(f, 2024)
    assert f.summ().other_income == 0


def test_distribution_reduces_vorabpauschale() -> None:
    f = feed(200, 220)
    f.buy("OT", 10, 200, 2022, 6)
    f.go(
        DividendPaid, 2023, 7, instrument_id="OT", gross=Money(D("10"), "EUR"),
        withholding=Money(D(0), "EUR"), net=Money(D("10"), "EUR"),
    )  # fmt: skip
    # min(35.70, 200 + 10) - 10 = 25.70, no Teilfreistellung (OTHER)
    year_start(f, 2024)
    assert f.summ().other_income == D("25.70")


def test_gain_below_basisertrag_caps_vorabpauschale() -> None:
    f = feed(200, 201)
    f.buy("OT", 10, 200, 2022, 6)
    year_start(f, 2024)
    assert f.summ().other_income == D("10")  # min(35.70, 10 * 1) = 10


def test_loss_year_gives_zero() -> None:
    f = feed(200, 190)
    f.buy("EQ", 10, 200, 2022, 6)
    year_start(f, 2024)
    assert f.summ().other_income == 0


def test_non_positive_basiszins_gives_zero() -> None:
    for year in (2021, 2022):
        f = feed(200, 220)
        f.buy("EQ", 10, 200, year, 1)
        assert year_start(f, year + 1) == []
        assert f.summ().other_income == 0
        assert not f.engine.flags_with(E.VORABPAUSCHALE)


def test_later_sale_subtracts_taxed_vorabpauschale() -> None:
    f = feed(200, 220)
    f.buy("EQ", 10, 200, 2022, 6)
    f.sell("EQ", 10, 230, 2024, 3)
    # 2023 Vorabpauschale 35.70 -> 24.99 taxed in 2024; gain 300 - 35.70 = 264.30, TF 30 % -> 185.01
    assert f.summ().other_income == D("24.99") + D("185.01")


def test_sale_in_the_year_has_no_vorabpauschale() -> None:
    f = feed(200, 220)
    f.buy("EQ", 10, 200, 2023, 1)
    f.sell("EQ", 10, 230, 2023, 3)
    assert year_start(f, 2024) == []
    assert f.summ().other_income == D("210.00")  # 2023 stays open: 300 * 0.7, nothing added


def test_partial_sale_deducts_proportionally() -> None:
    f = feed(200, 220)
    f.buy("OT", 10, 200, 2022, 6)
    f.sell("OT", 4, 230, 2024, 3)
    # taxed 35.70, sold 4/10 -> 14.28; gain 120 - 14.28 = 105.72 (OTHER: no TF); plus 35.70 settled
    assert f.summ().other_income == D("35.70") + D("105.72")
    f.sell("OT", 6, 230, 2024, 4)  # rest: 21.42 deducted; gain 180 - 21.42 = 158.58
    assert f.summ().other_income == D("35.70") + D("105.72") + D("158.58")


def test_without_price_source_or_basiszins_it_is_flagged() -> None:
    f = Feed()  # no fund prices
    f.buy("EQ", 10, 200, 2022, 6)
    f.buy("S", 1, 100, 2024, 1)
    flags = f.engine.flags_with(E.VORABPAUSCHALE)  # years 2022 and 2023, taxed in 2023 and 2024
    assert [(x.instrument_id, x.tax_year) for x in flags] == [("EQ", 2023), ("EQ", 2024)]
    g = feed(200, 220)  # 2039 has no Basiszins: never invented
    g.buy("EQ", 10, 200, 2039, 6)
    year_start(g, 2040)
    assert g.engine.flags_with(E.VORABPAUSCHALE)
    assert g.summ().other_income == 0


def test_missing_fund_price_stops_the_step() -> None:
    f = Feed(None, lambda iid, year: None)
    f.buy("EQ", 10, 200, 2022, 6)
    with pytest.raises(TaxNotModelled):
        f.buy("S", 1, 100, 2024, 1)


def test_multi_year_gap_settles_each_year() -> None:
    f = feed(200, 220)
    f.buy("OT", 10, 200, 2022, 6)
    f.buy("S", 1, 100, 2025, 1)  # 2023 (35.70) and 2024 (10 * 200 * 0.7 * 2.29 % = 32.06) settled
    assert [s.year for s in f.engine.summaries] == [2022, 2024]
    assert f.engine.summaries[-1].other_income == D("35.70")
    assert f.summ().other_income == D("32.06")  # 2025 holds the Vorabpauschale for 2024
