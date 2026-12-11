"""Tax engine golden tests; every expected number is hand-computed in the comments."""

from datetime import UTC, datetime
from decimal import Decimal as D
from typing import Any

import pytest

from foliosimlab.core.events import Buy, DividendPaid, Fee, LedgerEvent, Sell, TaxPaid, TaxRefund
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
        assert isinstance(e, TaxPaid | TaxRefund)
        out.append((type(e).__name__, e.kind, e.amount.amount))
    return out


def test_rules_table() -> None:
    assert rules_for(2009).pauschbetrag_single == D(801)
    assert rules_for(2022).pauschbetrag_joint == D(1602)
    assert rules_for(2023).pauschbetrag_single == D(1000)
    assert rules_for(2024).pauschbetrag_joint == D(2000)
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
    f.go(Fee, 2024, amount=Money(D("1"), "EUR"), instrument_id="UK")
    f.go(
        DividendPaid,
        2024,
        instrument_id="S",
        gross=Money(D("100"), "EUR"),
        withholding=Money(D("15"), "EUR"),
        net=Money(D("85"), "EUR"),
    )
    f.sell("UK", 1, 120, 2024)
    codes = {x.code for x in f.engine.flags}
    assert codes == {
        E.FUND_TYPE_UNKNOWN,
        E.FEES_IN_COST,
        E.WITHHOLDING_CREDIT,
    }
    assert [x.code for x in f.engine.flags_for(3)] == [E.WITHHOLDING_CREDIT]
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
