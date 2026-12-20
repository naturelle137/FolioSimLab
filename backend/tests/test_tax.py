"""Tax engine golden tests; every expected number is hand-computed in the comments."""

from datetime import UTC, date, datetime
from decimal import Decimal as D
from typing import Any

import pytest

from foliosimlab.core.events import (
    Buy,
    DividendPaid,
    Fee,
    LedgerEvent,
    Sell,
    TaxPaid,
    TaxRefund,
    Vorabpauschale,
)
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.money import Money
from foliosimlab.tax import engine as E
from foliosimlab.tax.engine import TaxEngine, TaxNotModelled, YearSummary
from foliosimlab.tax.fees import EXAMPLE_PROFILES
from foliosimlab.tax.profile import TaxProfile
from foliosimlab.tax.rules import TaxYearNotModelled, rules_for

P = "p"
INST = {
    "S": Instrument("S", InstrumentType.STOCK, "EUR"),
    "EQ": Instrument("EQ", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY),
    "MX": Instrument("MX", InstrumentType.ETF, "EUR", fund_type=FundType.MIXED),
    "OT": Instrument("OT", InstrumentType.ETF, "EUR", fund_type=FundType.OTHER),
    "UK": Instrument("UK", InstrumentType.ETF, "EUR"),
    "USD": Instrument("USD", InstrumentType.STOCK, "USD"),
    "US": Instrument("US", InstrumentType.STOCK, "EUR", dividend_country="US"),
    "CH": Instrument("CH", InstrumentType.STOCK, "EUR", dividend_country="CH"),
    "XX": Instrument("XX", InstrumentType.STOCK, "EUR", dividend_country="XX"),
    "EQF": Instrument(
        "EQF", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY, dividend_country="US"
    ),
}


class Feed:
    """Builds a gap-free event sequence and runs it through one engine."""

    def __init__(self, profile: TaxProfile | None = None, fund_prices: Any = None) -> None:
        self.engine = TaxEngine(P, INST, profile, fund_prices)
        self.seq = 0

    def go(self, e_cls: Any, year: int, month: int = 6, **kw: Any) -> list[LedgerEvent]:
        self.seq += 1
        e = e_cls(
            portfolio_id=P,
            sequence=self.seq,
            event_time=datetime(year, month, 1, tzinfo=UTC),
            **kw,
        )
        return self.engine.process(e)

    def summ(self) -> YearSummary:
        s = self.engine.summary()
        assert s is not None
        return s

    def buy(self, iid: str, qty: int, price: int, year: int, month: int = 1) -> list[LedgerEvent]:
        return self.go(
            Buy, year, month, instrument_id=iid, quantity=D(qty), price=D(price), currency="EUR"
        )

    def sell(self, iid: str, qty: int, price: int, year: int, month: int = 6) -> list[LedgerEvent]:
        return self.go(
            Sell, year, month, instrument_id=iid, quantity=D(qty), price=D(price), currency="EUR"
        )


def amounts(events: list[LedgerEvent]) -> list[tuple[str, str, D]]:
    out = []
    for e in events:
        if isinstance(e, Vorabpauschale):  # the record of the calculation, no money
            continue
        assert isinstance(e, TaxPaid | TaxRefund)
        out.append((type(e).__name__, e.kind, e.amount.amount))
    return out


def test_rules_table() -> None:
    assert rules_for(2009).pauschbetrag_single == D(801)
    assert rules_for(2022).pauschbetrag_joint == D(1602)
    assert rules_for(2023).pauschbetrag_single == D(1000)
    assert rules_for(2024).pauschbetrag_joint == D(2000)
    r27 = rules_for(2027)
    assert r27.year == 2027
    assert (r27.pauschbetrag_single, r27.pauschbetrag_joint) == (D(1000), D(2000))
    assert (r27.kapest_rate, r27.soli_rate) == (D("0.25"), D("0.055"))
    assert rules_for(2028).year == 2027  # beyond the table: extrapolated, engine flags it
    assert rules_for(2035).year != 2035  # extrapolated, engine flags it
    with pytest.raises(TaxYearNotModelled):
        rules_for(2008)


def test_gain_within_allowance_is_untaxed() -> None:
    f = Feed()
    f.buy("S", 10, 100, 2024)  # cost 1000
    assert f.sell("S", 10, 150, 2024) == []  # gain 500 <= 1000 allowance
    s = f.summ()
    assert (s.stock_pnl, s.allowance_used, s.kapest) == (D(500), D(500), D(0))


def test_gain_above_allowance_with_soli_and_church_tax() -> None:
    f = Feed(TaxProfile(church_tax_rate=D("0.09")))
    f.buy("S", 10, 100, 2024)
    ev = f.sell("S", 10, 400, 2024)  # gain 3000, allowance 1000 -> base 2000
    # KapESt = 2000 / (4 + 0.09) = 488.9976... -> 489.00 (4.09 * 489 = 2000.01)
    # Soli = 5.5 % * 489.00 = 26.895 -> 26.90 (half-even); KiSt = 9 % * 489.00 = 44.01
    assert amounts(ev) == [
        ("TaxPaid", "kapest", D("489.00")),
        ("TaxPaid", "soli", D("26.90")),
        ("TaxPaid", "kist", D("44.01")),
    ]
    assert ev[0].causation_id == "p:2"


def test_no_church_tax_and_joint_allowance() -> None:
    f = Feed()
    f.buy("S", 10, 100, 2024)
    ev = f.sell("S", 10, 400, 2024)  # base 2000: 25 % = 500.00; Soli 27.50
    assert amounts(ev) == [("TaxPaid", "kapest", D("500.00")), ("TaxPaid", "soli", D("27.50"))]
    j = Feed(TaxProfile(joint=True, freistellungsauftrag_share=D("0.5")))
    j.buy("S", 10, 100, 2024)
    # allowance 2000 * 0.5 = 1000 -> identical base
    assert amounts(j.sell("S", 10, 400, 2024)) == amounts(ev)


def test_stock_loss_does_not_offset_fund_gain_and_carries_forward() -> None:
    f = Feed()
    f.buy("S", 10, 200, 2024)  # 2000
    f.buy("EQ", 10, 100, 2024)  # 1000
    assert f.sell("S", 10, 100, 2024) == []  # stock loss -1000
    # Fund gain 2000 -> after 30 % Teilfreistellung 1400; the stock loss is NOT usable;
    # base 1400 - 1000 = 400 -> KapESt 100.00, Soli 5.50
    ev = f.sell("EQ", 10, 300, 2024)
    assert amounts(ev) == [("TaxPaid", "kapest", D("100.00")), ("TaxPaid", "soli", D("5.50"))]
    # Year change: allowance resets, stock-loss pot 1000 carries into 2025.
    f.buy("S", 10, 100, 2025)
    assert f.sell("S", 10, 250, 2025) == []  # gain 1500 - 1000 carry = 500 <= 1000
    s = f.summ()
    assert (s.year, s.allowance_used, s.stock_loss_carry_out) == (2025, D(500), D(0))
    assert f.engine.summaries[0].stock_loss_carry_out == D(1000)


def test_other_loss_offsets_stock_gain() -> None:
    f = Feed()
    f.buy("OT", 10, 400, 2024)  # 4000
    f.buy("S", 10, 100, 2024)
    assert f.sell("OT", 10, 150, 2024) == []  # other loss -2500 (no Teilfreistellung)
    # stock gain 3000 - 2500 = 500 -> within allowance
    assert f.sell("S", 10, 400, 2024) == []
    assert f.summ().allowance_used == D(500)


def test_refund_when_later_loss_in_same_year() -> None:
    f = Feed()
    f.buy("S", 10, 100, 2024)
    f.buy("S", 10, 100, 2024, 2)
    f.sell("S", 10, 400, 2024, 3)  # gain 3000 -> tax on 2000: 500.00 + 27.50
    ev = f.sell("S", 10, 100, 2024, 4)  # second lot sold at cost: 0, no change
    assert ev == []
    f.buy("S", 10, 300, 2024, 5)
    ev = f.sell("S", 10, 100, 2024, 6)  # loss -2000 -> net 1000 -> base 0: refund everything
    assert amounts(ev) == [("TaxRefund", "kapest", D("500.00")), ("TaxRefund", "soli", D("27.50"))]
    assert isinstance(ev[0], TaxRefund) and not isinstance(ev[0], TaxPaid)


def test_year_change_resets_allowance() -> None:
    f = Feed()
    f.buy("S", 20, 100, 2022)
    # 2022 allowance is 801: gain 1000 -> base 199 -> KapESt 49.75, Soli 2.74 (2.73625)
    ev = f.sell("S", 5, 300, 2022)  # gain 1000
    assert amounts(ev) == [("TaxPaid", "kapest", D("49.75")), ("TaxPaid", "soli", D("2.74"))]
    # 2023 allowance is 1000: a further gain of 1000 is fully free again
    assert f.sell("S", 5, 300, 2023) == []


def test_mixed_fund_teilfreistellung_and_dividend() -> None:
    f = Feed()
    f.buy("MX", 10, 100, 2024)
    f.sell("MX", 10, 500, 2024)  # gain 4000 * 0.85 = 3400
    assert f.summ().other_income == D("3400.00")
    ev = f.go(
        DividendPaid,
        2024,
        instrument_id="S",
        gross=Money(D("200"), "EUR"),
        withholding=Money(D("0"), "EUR"),
        net=Money(D("200"), "EUR"),
    )
    # base 3600 - 1000 = 2400 -> 600.00 total KapESt; 600 - already paid (2400*0.25=600) ...
    # before the dividend: base 2400 -> 600.00; after: 2600 -> 650.00; delta 50.00 (+Soli 2.75)
    assert amounts(ev) == [("TaxPaid", "kapest", D("50.00")), ("TaxPaid", "soli", D("2.75"))]


def test_flags_are_queryable() -> None:
    f = Feed()
    f.buy("UK", 1, 100, 2024)
    f.go(
        DividendPaid,
        2024,
        instrument_id="S",
        gross=Money(D("100"), "EUR"),
        withholding=Money(D("15"), "EUR"),
        net=Money(D("85"), "EUR"),
    )
    f.go(Fee, 2024, amount=Money(D("1"), "EUR"), instrument_id="UK")  # no order: unattributable
    f.sell("UK", 1, 120, 2024)
    codes = {x.code for x in f.engine.flags}
    assert codes == {
        E.FUND_TYPE_UNKNOWN,
        E.FEES_IN_COST,
        E.WITHHOLDING_CREDIT,
    }
    assert [x.code for x in f.engine.flags_for(2)] == [E.WITHHOLDING_CREDIT]
    assert [x.code for x in f.engine.flags_for(3)] == [E.FEES_IN_COST]
    assert not f.engine.flags_with(E.VORABPAUSCHALE)  # no year boundary crossed


def test_pre_2018_fund_flagged_without_teilfreistellung() -> None:
    f = Feed()
    f.buy("EQ", 1, 100, 2017)
    f.sell("EQ", 1, 200, 2017)
    assert f.summ().other_income == D(100)  # no 30 % before 2018
    assert f.engine.flags_with(E.PRE_2018_FUND)
    assert not f.engine.flags_with(E.VORABPAUSCHALE)


def test_extrapolated_year_flagged() -> None:
    f = Feed()
    f.buy("S", 1, 100, 2040)
    f.sell("S", 1, 110, 2040)
    assert f.engine.flags_with(E.RULES_EXTRAPOLATED)


def test_year_2027_not_flagged_2028_flagged() -> None:
    # Golden: 2027 sale, gain 100, allowance 1000 -> no tax; 2027 rules are table rules.
    f = Feed()
    f.buy("S", 1, 100, 2027)
    f.sell("S", 1, 200, 2027)
    assert not f.engine.flags_with(E.RULES_EXTRAPOLATED)
    assert f.summ().stock_pnl == D(100)
    g = Feed()
    g.buy("S", 1, 100, 2028)
    g.sell("S", 1, 110, 2028)
    assert g.engine.flags_with(E.RULES_EXTRAPOLATED)


def test_non_eur_stops_step() -> None:
    f = Feed()
    f.go(Buy, 2024, instrument_id="USD", quantity=D(1), price=D(10), currency="USD")
    with pytest.raises(TaxNotModelled):
        f.go(Sell, 2024, instrument_id="USD", quantity=D(1), price=D(20), currency="USD")


def test_profile_validation() -> None:
    with pytest.raises(ValueError):
        TaxProfile(church_tax_rate=D("0.05"))
    with pytest.raises(ValueError):
        TaxProfile(freistellungsauftrag_share=D("1.5"))


def test_fee_profiles() -> None:
    n, d, fb = (EXAMPLE_PROFILES[k] for k in ("neobroker", "direktbank", "filialbank"))
    assert all(p.is_example for p in (n, d, fb))
    assert n.fee(D(5000)) == D("1.00") and n.fee(D(100), savings_plan=True) == D("0.00")
    # Direktbank: 4.90 + 0.25 % * 10000 = 29.90; cap 59.90; savings plan 1.5 % of 100 = 1.50
    assert d.fee(D(10000)) == D("29.90")
    assert d.fee(D(100000)) == D("59.90")
    assert d.fee(D(100), savings_plan=True) == D("1.50")
    # Filialbank: 1 % of 500 = 5.00 -> minimum 9.90; savings plan 1.50 + 1 % * 100 = 2.50
    assert fb.fee(D(500)) == D("9.90")
    assert fb.fee(D(100), savings_plan=True) == D("2.50")


# -- foreign withholding tax credit (§ 32d Abs. 5, § 43a Abs. 3 EStG) ----------------------


def _div(f: Feed, iid: str, gross: str, wh: str, year: int = 2024, month: int = 6) -> list[Any]:
    g, w = D(gross), D(wh)
    return f.go(
        DividendPaid,
        year,
        month,
        instrument_id=iid,
        gross=Money(g, "EUR"),
        withholding=Money(w, "EUR"),
        net=Money(g - w, "EUR"),
    )


def test_us_dividend_treaty_rate_credit_in_full() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    ev = _div(f, "US", "1000", "150")  # 15 % treaty rate withheld
    # German tax 25 % * 1000 = 250.00; credit 150.00 -> KapESt 100.00; Soli 5.5 % = 5.50
    assert amounts(ev) == [("TaxPaid", "kapest", D("100.00")), ("TaxPaid", "soli", D("5.50"))]
    assert not f.engine.flags


def test_withholding_above_treaty_rate_is_capped_and_flagged() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    ev = _div(f, "CH", "1000", "350")  # Switzerland withholds 35 %, treaty cap 15 %
    # credit = min(350, 15 % * 1000 = 150, 250) = 150 -> KapESt 250 - 150 = 100.00; Soli 5.50
    assert amounts(ev) == [("TaxPaid", "kapest", D("100.00")), ("TaxPaid", "soli", D("5.50"))]
    assert [x.code for x in f.engine.flags] == [E.WITHHOLDING_REFUND]


def test_credit_waits_in_pot_inside_pauschbetrag() -> None:
    f = Feed()  # Sparer-Pauschbetrag 1000 in 2024
    assert _div(f, "US", "600", "90", month=3) == []  # base 0, credit 90 -> in pot
    ev = _div(f, "US", "900", "135", month=9)
    # income 1500 - 1000 = 500 -> 125.00 before credit; pot 90 + 135 = 225 -> tax 0, no payment
    assert ev == []
    ev = _div(f, "US", "2000", "300", month=11)
    # income 3500 - 1000 = 2500 -> 625.00; pot 525 -> KapESt 100.00; Soli 5.50
    assert amounts(ev) == [("TaxPaid", "kapest", D("100.00")), ("TaxPaid", "soli", D("5.50"))]


def _church(rate: str, share: str = "0") -> Feed:
    return Feed(TaxProfile(church_tax_rate=D(rate), freistellungsauftrag_share=D(share)))


def _taxes(kapest: str, soli: str, kist: str) -> list[tuple[str, str, D]]:
    return [
        ("TaxPaid", "kapest", D(kapest)),
        ("TaxPaid", "soli", D(soli)),
        ("TaxPaid", "kist", D(kist)),
    ]


@pytest.mark.parametrize(
    ("rate", "kapest", "soli", "kist"),
    [
        # § 32d Abs. 1 Satz 4: (e - 4q) / (4 + k) = (1000 - 4 * 150) / 4.09 = 97.7995 -> 97.80;
        # Soli 5.5 % = 5.379 -> 5.38; KiSt 9 % = 8.802 -> 8.80
        ("0.09", "97.80", "5.38", "8.80"),
        # 400 / 4.08 = 98.0392 -> 98.04; Soli 5.3922 -> 5.39; KiSt 8 % = 7.8432 -> 7.84
        ("0.08", "98.04", "5.39", "7.84"),
    ],
)
def test_credit_with_church_tax(rate: str, kapest: str, soli: str, kist: str) -> None:
    f = _church(rate)
    assert amounts(_div(f, "US", "1000", "150")) == _taxes(kapest, soli, kist)
    assert not f.engine.flags


def test_credit_with_church_tax_over_several_dividends() -> None:
    f = _church("0.09")
    # e = 600, q = 90: 240 / 4.09 = 58.68; Soli 3.2274 -> 3.23; KiSt 5.2812 -> 5.28
    assert amounts(_div(f, "US", "600", "90", month=3)) == _taxes("58.68", "3.23", "5.28")
    # e = 1500, q = 225: 600 / 4.09 = 146.70; Soli 8.07; KiSt 13.20; booked: the differences
    assert amounts(_div(f, "US", "900", "135", month=9)) == _taxes("88.02", "4.84", "7.92")


def test_credit_larger_than_the_tax_with_partly_used_pauschbetrag() -> None:
    f = _church("0.08", "1")  # Sparer-Pauschbetrag 1000 in 2024
    assert _div(f, "US", "400", "60", month=2) == []  # 400 of 1000 used, q = 60 waits
    # e = 1400 - 1000 = 400, q = 210: 400 - 840 < 0 -> no tax and no refund
    assert _div(f, "US", "1000", "150", month=5) == []
    assert (f.summ().kapest, f.summ().allowance_used) == (D("0"), D("1000"))
    # e = 2400, q = 510: (2400 - 2040) / 4.08 = 88.235 -> 88.24; Soli 4.85; KiSt 7.06
    assert amounts(_div(f, "US", "2000", "300", month=8)) == _taxes("88.24", "4.85", "7.06")


def test_dividends_booked_before_the_cut_over_keep_the_full_credit() -> None:
    f = _church("0.09")
    f.engine.credit_rules_from = date(2024, 6, 2)  # 1 June was booked before the fix
    # as booked: 1000 * 0.25 / 1.0225 = 244.50, less 150 = 94.50; 5.20; 8.50
    assert amounts(_div(f, "US", "1000", "150", month=6)) == _taxes("94.50", "5.20", "8.50")
    # The second dividend is credited by the statute: (0.25 * 2000 - 150) / 1.0225 = 342.298
    # -> 342.30, less the booked 150 = 192.30; Soli 10.5765 -> 10.58; KiSt 17.307 -> 17.31.
    # Booked on top of the first: 97.80, 5.38, 8.81 (the past 94.50 stays untouched)
    assert amounts(_div(f, "US", "1000", "150", month=7)) == _taxes("97.80", "5.38", "8.81")


def test_unknown_country_keeps_flag_and_gives_no_credit() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    for iid in ("S", "XX"):  # no country / country without rule
        ev = _div(f, iid, "100", "15")
        assert ev  # taxed on the gross dividend, no credit
    assert {x.code for x in f.engine.flags} == {E.WITHHOLDING_CREDIT}
    assert len(f.engine.flags) == 2


def test_fund_withholding_keeps_flag() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    _div(f, "EQF", "100", "15")
    assert E.WITHHOLDING_CREDIT in {x.code for x in f.engine.flags}
    assert f.summ().kapest == D("17.50")  # 70 * 25 %, no credit


# -- order fees in the tax basis (§ 20 Abs. 4 Satz 1 EStG; BMF "Einzelfragen zur
# Abgeltungsteuer" Rz. 92 f.). Rates 2024: Kapest 25 %, Soli 5.5 % of it, allowance 1000 EUR.


def fee(f: Feed, iid: str, amount: str, year: int = 2024, month: int = 6) -> list[LedgerEvent]:
    return f.go(Fee, year, month, amount=Money(D(amount), "EUR"), instrument_id=iid)


def test_buy_and_sell_fee_reduce_taxable_gain() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    f.buy("S", 100, 100, 2024)  # cost 10000.00
    fee(f, "S", "10", month=1)  # buy fee -> cost 10010.00
    f.sell("S", 100, 200, 2024)  # proceeds 20000.00
    # gain before sell fee 20000 - 10010 = 9990 -> kapest 2497.50
    assert D("2497.50") == f.summ().kapest
    out = fee(f, "S", "20")  # sell fee -> proceeds 19980, gain 9970 (20000 - 10010 - 20)
    # hand: 9970 * 25 % = 2492.50 (refund 5.00); soli 137.09 instead of 137.36 (refund 0.27)
    assert f.summ().stock_pnl == D("9970.00")
    assert f.summ().kapest == D("2492.50")
    assert amounts(out) == [("TaxRefund", "kapest", D("5.00")), ("TaxRefund", "soli", D("0.27"))]
    assert not f.engine.flags_with(E.FEES_IN_COST)


def test_partial_fifo_sell_allocates_buy_fee_pro_rata() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    f.buy("S", 10, 100, 2024, 1)
    fee(f, "S", "7", month=1)  # lot 1: 10 sh, cost 1007.00
    f.buy("S", 10, 100, 2024, 2)
    f.sell("S", 4, 150, 2024, 3)  # 4 sh of lot 1: cost 1007 * 4/10 = 402.80, proceeds 600
    assert f.summ().stock_pnl == D("197.20")
    fee(f, "S", "3", month=3)  # proceeds 597 -> gain 194.20
    assert f.summ().stock_pnl == D("194.20")
    f.sell("S", 6, 150, 2024, 4)  # rest of lot 1: cost 604.20, proceeds 900 -> +295.80
    assert f.summ().stock_pnl == D("490.00")  # 194.20 + 295.80


def test_sell_after_split_keeps_fee_basis() -> None:
    from foliosimlab.core.events import Split

    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    f.buy("S", 10, 100, 2024, 1)
    fee(f, "S", "10", month=1)  # cost 1010.00
    f.go(Split, 2024, 2, instrument_id="S", numerator=2, denominator=1)  # 20 sh, cost unchanged
    f.sell("S", 20, 60, 2024, 3)  # proceeds 1200 -> gain 190
    assert f.summ().stock_pnl == D("190.00")


def test_loss_with_fees_enters_loss_pot() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    f.buy("S", 10, 100, 2023, 1)
    fee(f, "S", "5", 2023, 1)  # cost 1005
    f.sell("S", 10, 90, 2023, 6)  # proceeds 900
    fee(f, "S", "5", 2023, 6)  # proceeds 895 -> loss 110
    assert f.summ().stock_pnl == D("-110.00")
    assert f.summ().stock_loss_carry_out == D("110.00")
    f.buy("S", 10, 100, 2024, 1)
    f.sell("S", 10, 130, 2024, 6)  # gain 300 - 110 carried = 190 -> kapest 47.50
    assert f.summ().kapest == D("47.50")


def test_fund_fee_is_deducted_before_teilfreistellung() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    f.buy("EQ", 10, 100, 2024, 1)
    fee(f, "EQ", "10", month=1)  # cost 1010
    f.sell("EQ", 10, 150, 2024, 6)  # proceeds 1500
    fee(f, "EQ", "10")  # proceeds 1490: gain 480 * (1 - 30 %) = 336.00
    assert f.summ().other_income == D("336.00")
    assert not f.engine.flags_with(E.FEES_IN_COST)


def test_custody_fee_is_neither_basis_nor_flagged() -> None:
    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    f.buy("S", 1, 100, 2024, 1)
    f.go(Fee, 2024, 2, amount=Money(D("5"), "EUR"))  # § 20 Abs. 9 EStG: not deductible
    f.sell("S", 1, 150, 2024, 3)
    assert f.summ().stock_pnl == D("50.00")
    assert not f.engine.flags


def test_fee_on_cash_merger_reduces_proceeds() -> None:
    from foliosimlab.core.events import CashMerger

    f = Feed(TaxProfile(freistellungsauftrag_share=D(0)))
    f.buy("S", 10, 100, 2024, 1)  # cost 1000
    f.go(CashMerger, 2024, 3, instrument_id="S", cash_per_share=D("130"), currency="EUR")
    assert f.summ().stock_pnl == D("300.00")  # proceeds 1300
    fee(f, "S", "10", month=3)  # proceeds 1290 -> gain 290 (§ 20 Abs. 4 Satz 1 EStG)
    assert f.summ().stock_pnl == D("290.00")
    assert not f.engine.flags_with(E.FEES_IN_COST)
