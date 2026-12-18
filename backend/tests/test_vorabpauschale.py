"""Vorabpauschale golden tests (§§ 18-20 InvStG); expected numbers are hand-computed.

Basiszins: 2023 = 2.55 % -> Basisertrag rate 0.7 * 2.55 % = 1.785 %.
"""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.core.events import DividendPaid, LedgerEvent
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.money import Money
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.sim.config import DividendMode, SimConfig
from foliosimlab.tax import engine as E
from foliosimlab.tax.engine import TaxNotModelled
from foliosimlab.tax.profile import TaxProfile
from foliosimlab.tax.rules import basiszins_for
from test_sim import NOW, World, action, bars, world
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


# -- liquidation value across year changes (#226) --------------------------------
#
# One equity fund, start capital 1,000,000, weight 0.9: 8,999.99 shares at 100 (cost
# 900,000.00 with the 1.00 fee). Close 110 from October 2023; the allowance is 1,000.
#
# 2023-12-29, sold in 2023: gain 989,998.90 - 900,000 = 89,998.90, TF 30 % -> 62,999.23,
# less allowance 61,999.23: KapESt 15,499.81 + Soli 852.49 = 16,352.30, fee 1.00.
# Net: 1,089,998.90 - 16,353.30 = 1,073,645.60.
# 2024-01-01, booked: Vorabpauschale 899,999 * 1.785 % = 16,064.98, TF 30 % -> 11,245.49,
# less allowance 10,245.49: KapESt 2,561.37 + Soli 140.88 = 2,702.25.
# Sold in 2024: gain 89,998.90 - 16,064.98 = 73,933.92, TF 30 % -> 51,753.74, no allowance
# left; year total 62,999.23 as above, so 16,352.30 - 2,702.25 = 13,650.05 is still due.
# Net: (1,089,998.90 - 2,702.25) - 13,650.05 - 1.00 = 1,073,645.60, the same.


def held_fund(
    tmp_path: Path, last: date, savings: str = "0", dividend: bool = False, **config: Any
) -> World:
    """Portfolio "p": the fund above, simulated on every weekday from 2023 to ``last``."""
    w = world(tmp_path)
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    first = date(2023, 1, 2)
    every = (first + timedelta(days=i) for i in range((last - first).days + 1))
    prices = {
        d: "100" if d < date(2023, 10, 9) else "110" if d < date(2024, 7, 1) else "120"
        for d in every
        if d.weekday() < 5
    }
    bars(w, "F", prices)
    if dividend:
        action(w, "F", date(2024, 1, 3), CorporateActionKind.DIVIDEND, "0.10")
    cfg = SimConfig(
        ("F",), first, D("1000000"), D(savings), 3,
        dividend_mode=DividendMode.PAYOUT,
        strategy={"kind": "target_weights", "weights": {"F": "0.9"}},
        **config,
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    return w


def valuations(data_dir: Path) -> dict[str, dict[str, Any]]:
    response = TestClient(create_app(data_dir)).get("/api/portfolios/p/performance")
    assert response.status_code == 200
    return {v["day"]: v for v in response.json()["valuations"]}


def net(data_dir: Path, *days: str) -> list[D]:
    got = valuations(data_dir)
    assert all(got[d]["flags"] == [] for d in days)
    return [D(got[d]["net_liquidation_value"]) for d in days]


def test_liquidation_value_is_continuous_across_the_year_change(tmp_path: Path) -> None:
    held_fund(tmp_path, date(2024, 1, 5))
    days = ("2023-01-02", "2023-12-29", "2024-01-01", "2024-01-05")
    assert net(tmp_path, *days) == [D("999998.00")] + [D("1073645.60")] * 3


def test_liquidation_value_across_the_year_change_with_church_tax(tmp_path: Path) -> None:
    # k = 9 %: KapESt = base * 25 % / 1.0225. Sold in 2023: 15,158.74 + Soli 833.73 +
    # KiSt 1,364.29 = 17,356.76, fee 1.00; net 1,089,998.90 - 17,357.76 = 1,072,641.14.
    # Booked 2024: 2,505.01 + 137.78 + 225.45 = 2,868.24, credited against the same total.
    held_fund(tmp_path, date(2024, 1, 2), church_tax_rate=D("0.09"))
    assert net(tmp_path, "2023-12-29", "2024-01-01") == [D("1072641.14")] * 2


def test_liquidation_value_with_a_dividend_early_in_the_new_year(tmp_path: Path) -> None:
    # 8,999.99 * 0.10 = 900.00, TF 30 % -> 630.00 taxed (allowance used): 157.50 + 8.66.
    # The net dividend 733.84 is paid out the same day, so the value stays where it was.
    held_fund(tmp_path, date(2024, 1, 5), dividend=True)
    days = ("2023-12-29", "2024-01-02", "2024-01-03", "2024-01-05")
    assert net(tmp_path, *days) == [D("1073645.60")] * 4


def test_liquidation_value_with_a_savings_plan_early_in_the_new_year(tmp_path: Path) -> None:
    # 500 on the 3rd of each month, free of fees: a purchase at an unchanged price adds
    # exactly the 500 deposited; the year change itself adds nothing.
    held_fund(tmp_path, date(2024, 1, 5), savings="500")
    before, turn, bought = net(tmp_path, "2023-12-29", "2024-01-02", "2024-01-03")
    assert turn == before
    assert bought == turn + D("500")


def test_liquidation_value_across_two_year_changes_without_events(tmp_path: Path) -> None:
    # Close 120 from July 2024. 2024-12-31: the 2024 allowance went to the 2023
    # Vorabpauschale, so the whole sale is taxed. Gain 1,079,998.80 - 900,000 - 16,064.98,
    # TF -> 114,753.67; year 125,999.16 - 1,000: 31,249.79 + 1,718.74 = 32,968.53, less
    # 2,702.25 paid, fee 1.00; net 1,177,296.55 - 30,267.28 = 1,147,029.27.
    # 2025-01-01 books 2,666.20 for 2024 (989,998.90 * 1.603 % = 15,869.68, TF -> 11,108.78,
    # less allowance: 2,527.20 + 139.00). That part of the gain is now sheltered by the new
    # year's allowance: the value is higher by 1,000 * 25 % * 1.055 = 263.75, and only that.
    held_fund(tmp_path, date(2025, 1, 3))
    days = ("2024-01-01", "2024-12-31", "2025-01-01", "2025-01-03")
    assert net(tmp_path, *days) == [
        D("1073645.60"),
        D("1147029.27"),
        D("1147293.02"),
        D("1147293.02"),
    ]


def test_missing_price_for_the_vorabpauschale_is_flagged(tmp_path: Path) -> None:
    w = held_fund(tmp_path, date(2024, 1, 3))
    (tmp_path / "market" / "bars" / "t__F.parquet").unlink()
    bars(w, "F", {date(2024, 1, d): "110" for d in (1, 2, 3)})  # no price of 2023 is left
    got = valuations(tmp_path)
    for day in ("2024-01-01", "2024-01-03"):
        assert got[day]["net_liquidation_value"] is None
        assert got[day]["flags"] == ["performance.liquidation_not_modelled"]
