"""Vorabpauschale golden tests (§§ 18-20 InvStG); expected numbers are hand-computed.

Basiszins: 2023 = 2.55 % -> Basisertrag rate 0.7 * 2.55 % = 1.785 %.
"""

import asyncio
import json
import time
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.core.events import (
    Deposit,
    DividendPaid,
    LedgerEvent,
    Sell,
    Split,
    TaxPaid,
    Vorabpauschale,
)
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.money import Money
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.mcp.server import make_mcp
from foliosimlab.sim.config import DividendMode, SimConfig
from foliosimlab.sim.engine import fund_prices
from foliosimlab.tax import engine as E
from foliosimlab.tax.engine import TaxNotModelled
from foliosimlab.tax.profile import TaxProfile
from foliosimlab.tax.rules import basiszins_for
from test_sim import NOW, World, action, bars, world
from test_tax import Feed, amounts

NO_ALLOWANCE = TaxProfile(freistellungsauftrag_share=D(0))


def feed(start: int, end: int, profile: TaxProfile | None = None) -> Feed:
    """Every fund costs ``start`` at the beginning and ``end`` at the end of every year."""
    return Feed(profile, lambda iid, year: E.FundYear(D(start), D(end), date(year, 1, 2)))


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
    f = Feed(None, lambda iid, year: E.FundYear(D(100), D(110), date(year, 1, 2)))
    f.engine.split_rules_from = 2024  # 2023 was settled by v1.1.5
    f.buy("OT", 10, 200, 2022, 6)
    distribute(f, "10")
    split(f, 2, 1)
    year_start(f, 2024)
    assert f.summ().other_income == D("15.70")  # the booked amount, deducted on a later sale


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
    assert fund_prices(store)("OT", 2023) == (D("50"), D("55"), date(2023, 1, 2))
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
    assert fund_prices(store)("OT", 2023) == (D("100"), D("110"), date(2023, 1, 2))


# -- liquidation value across year changes (#226) --------------------------------
#
# One equity fund, start capital 1,000,000, weight 0.9: 8,999.99 shares at 100 (cost
# 900,000.00 with the 1.00 fee). Close 110 from October 2023; the allowance is 1,000.
#
# 2023-12-29, sold in 2023: gain 989,998.90 - sale fee 1.00 (§ 20 Abs. 4 Satz 1 EStG)
# - 900,000 = 89,997.90, TF 30 % -> 62,998.53, less allowance 61,998.53:
# KapESt 15,499.63 + Soli 852.48 = 16,352.11, fee 1.00.
# Net: 1,089,998.90 - 16,353.11 = 1,073,645.79.
# 2024-01-01, booked: Vorabpauschale 899,999 * 1.785 % = 16,064.98, TF 30 % -> 11,245.49,
# less allowance 10,245.49: KapESt 2,561.37 + Soli 140.88 = 2,702.25.
# Sold in 2024: gain 89,997.90 - 16,064.98 = 73,932.92, TF 30 % -> 51,753.04, no allowance
# left; year total 62,998.53 as above, so 16,352.11 - 2,702.25 = 13,649.86 is still due.
# Net: (1,089,998.90 - 2,702.25) - 13,649.86 - 1.00 = 1,073,645.79, the same.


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
    assert net(tmp_path, *days) == [D("999998.00")] + [D("1073645.79")] * 3


def test_liquidation_value_across_the_year_change_with_church_tax(tmp_path: Path) -> None:
    # k = 9 %: KapESt = base * 25 % / 1.0225. Sold in 2023: 15,158.56 + Soli 833.72 +
    # KiSt 1,364.27 = 17,356.55, fee 1.00; net 1,089,998.90 - 17,357.55 = 1,072,641.35.
    # Booked 2024: 2,505.01 + 137.78 + 225.45 = 2,868.24, credited against the same total.
    held_fund(tmp_path, date(2024, 1, 2), church_tax_rate=D("0.09"))
    assert net(tmp_path, "2023-12-29", "2024-01-01") == [D("1072641.35")] * 2


def test_liquidation_value_with_a_dividend_early_in_the_new_year(tmp_path: Path) -> None:
    # 8,999.99 * 0.10 = 900.00, TF 30 % -> 630.00 taxed (allowance used): 157.50 + 8.66.
    # The net dividend 733.84 is paid out the same day, so the value stays where it was.
    held_fund(tmp_path, date(2024, 1, 5), dividend=True)
    days = ("2023-12-29", "2024-01-02", "2024-01-03", "2024-01-05")
    assert net(tmp_path, *days) == [D("1073645.79")] * 4


def test_liquidation_value_with_a_savings_plan_early_in_the_new_year(tmp_path: Path) -> None:
    # 500 on the 3rd of each month, free of fees: a purchase at an unchanged price adds
    # exactly the 500 deposited; the year change itself adds nothing.
    held_fund(tmp_path, date(2024, 1, 5), savings="500")
    before, turn, bought = net(tmp_path, "2023-12-29", "2024-01-02", "2024-01-03")
    assert turn == before
    assert bought == turn + D("500")


def test_liquidation_value_across_two_year_changes_without_events(tmp_path: Path) -> None:
    # Close 120 from July 2024. 2024-12-31: the 2024 allowance went to the 2023
    # Vorabpauschale, so the whole sale is taxed. Gain 1,079,998.80 - fee 1.00 - 900,000
    # - 16,064.98, TF -> 114,752.97; year 125,998.46 - 1,000: 31,249.62 + 1,718.73 =
    # 32,968.35, less 2,702.25 paid, fee 1.00; net 1,177,296.55 - 30,267.10 = 1,147,029.45.
    # 2025-01-01 books 2,666.20 for 2024 (989,998.90 * 1.603 % = 15,869.68, TF -> 11,108.78,
    # less allowance: 2,527.20 + 139.00). That part of the gain is now sheltered by the new
    # year's allowance. Sold in 2025: taxable 103,644.20 + 11,108.78 - 1,000 = 113,752.98:
    # 28,438.24 + 1,564.10 = 30,002.34, less 2,666.20 paid; net 1,174,630.35 - 27,336.14 - 1.00
    # = 1,147,293.21 (higher by the allowance's 263.75, plus 0.01 cent rounding).
    held_fund(tmp_path, date(2025, 1, 3))
    days = ("2024-01-01", "2024-12-31", "2025-01-01", "2025-01-03")
    assert net(tmp_path, *days) == [
        D("1073645.79"),
        D("1147029.45"),
        D("1147293.21"),
        D("1147293.21"),
    ]


def test_booked_vorabpauschale_does_not_need_the_prices_again(tmp_path: Path) -> None:
    w = held_fund(tmp_path, date(2024, 1, 3))
    before = net(tmp_path, "2024-01-01", "2024-01-03")
    (tmp_path / "market" / "bars" / "t__F.parquet").unlink()
    bars(w, "F", {date(2024, 1, d): "110" for d in (1, 2, 3)})  # no price of 2023 is left
    assert net(tmp_path, "2024-01-01", "2024-01-03") == before


# -- tax larger than the free cash (#249) ----------------------------------------
#
# The issue's repro: one accumulating equity ETF, 1,000,000 start capital, closes 100, 101, 101.
# Weight 1: 9,999.99 shares and no cash left. Vorabpauschale 2023: the gain 9,999.99 is below
# the Basisertrag (999,999 * 1.785 %), TF 30 % -> 6,999.99, less allowance 1,000 -> 5,999.99:
# KapESt 1,500.00 + Soli 82.50 = 1,582.50.
# Weight 0.999: 9,989.99 shares, 1,000.00 cash. Vorabpauschale 9,989.99 -> 6,992.99, less
# 1,000: KapESt 1,498.25 + Soli 82.40 = 1,580.65; 580.65 are missing.


def accumulating(tmp_path: Path, weight: str) -> World:
    w = world(tmp_path)
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    prices = {date(2023, 1, 2): "100", date(2023, 12, 28): "101", date(2024, 1, 2): "101"}
    bars(w, "F", prices)
    cfg = SimConfig(
        ("F",), date(2023, 1, 2), D("1000000"), D(0), 3,
        strategy={"kind": "target_weights", "weights": {"F": weight}},
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    return w


def shortfalls(w: World) -> list[dict[str, Any]]:
    return [d.payload for d in list_decisions(w.engine, "p") if d.kind == "tax_shortfall"]


@pytest.mark.parametrize(
    ("weight", "cash", "tax", "missing"),
    [("1", "0.00", "1582.50", "1582.50"), ("0.999", "1000.00", "1580.65", "580.65")],
)
def test_tax_above_the_free_cash_is_paid_in(
    tmp_path: Path, weight: str, cash: str, tax: str, missing: str
) -> None:
    w = accumulating(tmp_path, weight)
    assert w.sim.advance("p").last_day == date(2024, 1, 2)

    events = w.ledger.events("p")
    turn = [e for e in events if e.event_time.date() == date(2024, 1, 2)]
    deposit, assessed, *taxes = turn
    assert isinstance(deposit, Deposit) and deposit.amount.amount == D(missing)
    assert isinstance(assessed, Vorabpauschale) and assessed.year == 2023
    assert [type(e) for e in taxes] == [TaxPaid, TaxPaid]
    assert sum((e.amount.amount for e in taxes if isinstance(e, TaxPaid)), D(0)) == D(tax)
    assert {e.decision_id for e in [deposit, *taxes]} == {deposit.decision_id}
    assert w.ledger.state("p").cash["EUR"] == 0
    assert not [e for e in events if isinstance(e, Sell)]
    [record] = shortfalls(w)
    assert (record["year"], record["cash_before"], record["tax"], record["amount"]) == (
        "2023", cash, tax, missing,
    )  # fmt: skip


def test_tax_covered_by_cash_needs_no_payment(tmp_path: Path) -> None:
    w = accumulating(tmp_path, "0.9")
    w.sim.advance("p")
    assert not shortfalls(w)
    assert len([e for e in w.ledger.events("p") if isinstance(e, Deposit)]) == 1


def test_shortfall_is_the_same_after_resuming_and_is_not_repeated(tmp_path: Path) -> None:
    w = accumulating(tmp_path / "once", "1")
    w.sim.advance("p")
    parts = accumulating(tmp_path / "parts", "1")
    parts.sim.advance("p", date(2023, 12, 28))
    parts.sim.advance("p")
    bars(parts, "F", {date(2024, 1, 3): "101"})
    parts.sim.advance("p")  # replays the ledger with the payment in it
    assert parts.ledger.events("p") == w.ledger.events("p")
    assert shortfalls(parts) == shortfalls(w)


def test_shortfall_through_the_api_is_visible_and_not_a_return(tmp_path: Path) -> None:
    accumulating(tmp_path, "1")
    client = TestClient(create_app(tmp_path))
    job = client.post("/api/portfolios/p/advance", json={}).json()
    while job["state"] == "running":
        time.sleep(0.02)
        job = client.get(f"/api/jobs/{job['job_id']}").json()
    assert (job["state"], job["error"], job["last_day"]) == ("done", None, "2024-01-02")

    decisions = client.get("/api/portfolios/p/decisions").json()
    n, record = next((i, d) for i, d in enumerate(decisions, 1) if d["kind"] == "tax_shortfall")
    assert record["reason_key"] == "vorabpauschale_shortfall"
    explained = client.get(f"/api/portfolios/p/decisions/{n}/explanation").json()
    text = json.dumps(explained, ensure_ascii=False)
    assert "Nachschuss für die Steuer" in text and "1.582,50" in text

    perf = client.get("/api/portfolios/p/performance").json()
    assert all(v["flags"] == [] for v in perf["valuations"])
    # The paid-in money is a flow: the day's return is the tax alone, -1,582.50 / 1,009,998.99.
    before, after = (D(p["value"]) for p in perf["series"][-2:])
    assert (after / before - 1).quantize(D("0.000001")) == D("-0.001567")

    replay = client.post(
        "/api/portfolios/p/counterfactual",
        json={"alternative": {"kind": "replay"}, "fork_date": "2023-12-28"},
    )
    assert replay.status_code == 200, replay.text


def test_split_after_the_last_bar_of_the_year_restates_the_year_end_price(tmp_path: Path) -> None:
    store = market(
        tmp_path, {date(2023, 1, 2): "100", date(2023, 12, 28): "110"}, [(date(2023, 12, 29), "a")]
    )
    # No bar on the ex-date (#270): both prices per new share, 100 / 2 and 110 / 2.
    assert fund_prices(store)("OT", 2023) == (D("50"), D("55"), date(2023, 1, 2))
    f = Feed(None, fund_prices(store))
    f.buy("OT", 10, 100, 2022, 6)
    split(f, 2, 1)
    # 20 units * 50 * 2.55 % * 0.7 = 17.85 (§ 18 Abs. 1 InvStG), below the gain 20 * 5 = 100
    year_start(f, 2024)
    assert f.summ().other_income == D("17.85")


# -- no price at the start of the year (#302) -----------------------------------
#
# § 18 Abs. 1 Satz 2 InvStG takes the price at the beginning of the calendar year. 10,000 EUR
# less 1.00 fee buy 99.99 units of an equity ETF at 100 on 2023-12-01, no allowance. 2024:
# Basiszins 2.29 % (rate 1.603 %), last price 150, Teilfreistellung 30 %.
# First 2024 price 101: 101 * 99.99 * 1.603 % = 161.89, TF -> 113.32: KapESt 28.33 + Soli 1.56.
# First 2024 price 140: 224.39, TF -> 157.07: KapESt 39.27 + Soli 2.16.
# Only the price of 2024-12-31: start = end, no gain, no Vorabpauschale.
# 2023 is flagged in every case: the first price of that year is the purchase's (2023-12-01).

LATE = "vorabpauschale_start_price_late"


def december_fund(tmp_path: Path, start_2024: dict[date, str]) -> World:
    w = world(tmp_path)
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    bars(w, "F", {
        date(2023, 12, 1): "100", date(2023, 12, 29): "101", **start_2024,
        date(2024, 12, 31): "150", date(2025, 1, 2): "150",
    })  # fmt: skip
    cfg = SimConfig(
        ("F",), date(2023, 12, 1), D("10000"), D(0), 1,
        freistellungsauftrag_share=D(0), strategy={"kind": "passive", "instrument": "F"},
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    return w


def performance(data_dir: Path, **params: Any) -> dict[str, Any]:
    client = TestClient(create_app(data_dir))
    response = client.get("/api/portfolios/p/performance", params=params)
    assert response.status_code == 200
    return dict(response.json())


def late_years(data: dict[str, Any]) -> list[tuple[str, str, int]]:
    assert all(n["code"] == LATE for n in data["tax_notices"])
    return [(n["instrument_id"], n["name"], n["year"]) for n in data["tax_notices"]]


def booked_for(w: World, year: int) -> list[D]:
    return [
        e.amount.amount
        for e in w.ledger.events("p")
        if isinstance(e, TaxPaid) and str(e.causation_id).endswith(f"vorabpauschale:{year}")
    ]


@pytest.mark.parametrize(
    ("start_2024", "booked", "net_value", "years"),
    [
        ({date(2024, 1, 2): "101"}, ["28.33", "1.56"], "14106.27", [2023]),
        ({date(2024, 7, 1): "140"}, ["39.27", "2.16"], "14117.81", [2023, 2024]),
        ({}, [], "14076.38", [2023, 2024]),
    ],
)
def test_late_start_price_is_named_and_changes_no_amount(
    tmp_path: Path, start_2024: dict[date, str], booked: list[str], net_value: str, years: list[int]
) -> None:
    w = december_fund(tmp_path, start_2024)
    assert booked_for(w, 2024) == [D(x) for x in booked]
    assert booked_for(w, 2023) == [D("1.46"), D("0.08")]
    for params in ({}, {"net_values": False}):
        data = performance(tmp_path, **params)
        assert late_years(data) == [("F", "F", y) for y in years]
        assert data["valuations"][-1]["flags"] == [LATE]
    # Net liquidation value as before the notice existed.
    assert performance(tmp_path)["valuations"][-1]["net_liquidation_value"] == net_value


def test_late_start_price_notice_reaches_mcp(tmp_path: Path) -> None:
    december_fund(tmp_path, {})
    server = make_mcp(create_app(tmp_path))
    got: Any = asyncio.run(server.call_tool("get_performance", {"portfolio_id": "p"}))
    payload = got[1] if isinstance(got, tuple) else json.loads(got[0].text)
    assert late_years(payload["data"]) == [("F", "F", 2023), ("F", "F", 2024)]


def test_late_start_price_added_afterwards_leaves_booked_events(tmp_path: Path) -> None:
    w = december_fund(tmp_path, {date(2024, 7, 1): "140"})
    before = w.ledger.events("p")
    bars(w, "F", {date(2024, 1, 2): "101", date(2025, 1, 3): "150"})
    w.sim.advance("p")
    assert w.ledger.events("p") == before
    assert booked_for(w, 2024) == [D("39.27"), D("2.16")]


@pytest.mark.parametrize(
    ("first", "year", "flagged"),
    [
        (date(2024, 1, 10), 2024, False),
        (date(2024, 1, 11), 2024, True),
        (date(2022, 7, 1), 2022, False),  # Basiszins -0.05 %: no Vorabpauschale (§ 18 Abs. 1)
    ],
)
def test_latest_date_of_a_start_price(
    tmp_path: Path, first: date, year: int, flagged: bool
) -> None:
    store = market(tmp_path, {first: "100", date(year, 12, 30): "100"}, [])
    f = Feed(None, fund_prices(store))
    f.buy("OT", 10, 100, year, 1)
    year_start(f, year + 1)
    # End = start price, so the Vorabpauschale is 0 and the notice does not depend on an amount.
    assert [(x.tax_year, x.instrument_id) for x in f.engine.flags_with(E.VORAB_START_LATE)] == (
        [(year, "OT")] if flagged else []
    )
