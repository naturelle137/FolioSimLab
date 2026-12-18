"""Vorabpauschale golden tests (§§ 18-20 InvStG); expected numbers are hand-computed.

Basiszins: 2023 = 2.55 % -> Basisertrag rate 0.7 * 2.55 % = 1.785 %.
"""

from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path

import pytest

from foliosimlab.core.events import DividendPaid, LedgerEvent, Split
from foliosimlab.core.money import Money
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind
from foliosimlab.data.store import MarketStore
from foliosimlab.sim.engine import fund_prices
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


# -- splits (§ 18 Abs. 1 InvStG: values and distributions per unit on one share basis;
#    § 19 Abs. 1 InvStG: what was taxed is deducted on the later sale) ------------------


def distribute(f: Feed, amount: str, month: int = 3) -> None:
    money = Money(D(amount), "EUR")
    f.go(
        DividendPaid, 2023, month, instrument_id="OT", gross=money,
        withholding=Money(D(0), "EUR"), net=money,
    )  # fmt: skip


def split(f: Feed, numerator: int, denominator: int, month: int = 7) -> None:
    f.go(Split, 2023, month, instrument_id="OT", numerator=numerator, denominator=denominator)


def test_distribution_before_a_split_is_scaled_to_the_new_units() -> None:
    f = feed(100, 110)  # prices per unit on the post-split basis
    f.buy("OT", 10, 200, 2022, 6)
    distribute(f, "10")
    split(f, 2, 1)
    # 20 units: Basisertrag 20 * 100 * 0.7 * 2.55 % = 35.70; gain 200, distributed 10;
    # min(35.70, 200 + 10) - 10 = 25.70 (§ 18 Abs. 1 Satz 1-3 InvStG)
    year_start(f, 2024)
    assert f.summ().other_income == D("25.70")


def test_distribution_before_a_reverse_split_is_scaled() -> None:
    f = feed(200, 220)
    f.buy("OT", 20, 100, 2022, 6)
    distribute(f, "10")
    split(f, 1, 2)
    year_start(f, 2024)  # 10 units: min(35.70, 200 + 10) - 10 = 25.70
    assert f.summ().other_income == D("25.70")


def test_split_and_partial_sale_after_a_distribution() -> None:
    f = feed(100, 110)
    f.buy("OT", 10, 200, 2022, 6)
    distribute(f, "10")  # 1.00 per old unit, 0.50 per new unit
    split(f, 2, 1)
    f.sell("OT", 5, 110, 2023, 9)
    # 15 units: distributed 7.50; Basisertrag 15 * 100 * 1.785 % = 26.775; gain 150;
    # min(26.775, 157.50) - 7.50 = 19.275 -> 19.28
    year_start(f, 2024)
    assert f.summ().other_income == D("19.28")
    # § 19 Abs. 1 InvStG: all 15 units deduct 19.28: 15 * 110 - 15 * 100 - 19.28 = 130.72
    f.sell("OT", 15, 110, 2024, 3)
    assert f.summ().other_income == D("19.28") + D("130.72")


def test_years_booked_before_the_fix_are_rebuilt_as_booked() -> None:
    f = Feed(None, lambda iid, year: (D(100), D(110)))
    f.engine.split_rules_from = 2024  # 2023 was settled by v1.1.5
    f.buy("OT", 10, 200, 2022, 6)
    distribute(f, "10")
    split(f, 2, 1)
    year_start(f, 2024)
    assert f.summ().other_income == D("15.70")  # the booked amount, deducted on a later sale


NOW = datetime(2024, 1, 1, tzinfo=UTC)


def market(tmp_path: Path, closes: dict[date, str], splits: list[tuple[date, str]]) -> MarketStore:
    """Raw closes; every split is reported by each of the providers given."""
    store = MarketStore(tmp_path)
    store.write_bars(
        [Bar("OT", d, D(p), None, None, "csv", f"t:{d}") for d, p in closes.items()], NOW
    )
    store.write_actions(
        [
            CorporateAction("OT", d, CorporateActionKind.SPLIT, D("2"), provider, f"t:{d}")
            for d, provider in splits
        ],
        NOW,
    )
    return store


def test_split_reported_by_two_providers_is_applied_once(tmp_path: Path) -> None:
    store = market(
        tmp_path,
        {date(2023, 1, 2): "100", date(2023, 12, 29): "55"},
        [(date(2023, 7, 3), "csv"), (date(2023, 7, 3), "yahoo")],
    )
    assert fund_prices(store)("OT", 2023) == (D("50"), D("55"))
    f = Feed(None, fund_prices(store))
    f.buy("OT", 10, 100, 2022, 6)
    split(f, 2, 1)
    # 20 units: Basisertrag 20 * 50 * 1.785 % = 17.85 < gain 20 * 5 = 100 (§ 18 Abs. 1 InvStG)
    year_start(f, 2024)
    assert f.summ().other_income == D("17.85")


@pytest.mark.parametrize("ex_date", [date(2023, 1, 1), date(2023, 1, 2)])
def test_split_up_to_the_first_bar_does_not_change_the_start_price(
    tmp_path: Path, ex_date: date
) -> None:
    store = market(
        tmp_path, {date(2023, 1, 2): "100", date(2023, 12, 29): "110"}, [(ex_date, "csv")]
    )
    # The first close is already a post-split price (§ 18 Abs. 1 Satz 2 InvStG: first
    # redemption price of the year)
    assert fund_prices(store)("OT", 2023) == (D("100"), D("110"))
