"""Stock-for-stock merger (Aktientausch): ledger, tax and simulation golden tests.

§ 20 Abs. 4a Satz 1 EStG: the new shares take the place of the old ones (cost basis, acquisition
date); Satz 2: a cash consideration received in addition is income under § 20 Abs. 1 Nr. 1 EStG.
All fixtures are synthetic; expected numbers are hand-computed in the comments.
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.core.events import Buy, Deposit, LedgerEvent, Sell, StockMerger
from foliosimlab.core.events import Buy as Buy_
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.core.ledger import LedgerError, LedgerState
from foliosimlab.core.money import Money
from foliosimlab.data.csv_import import CsvProvider
from foliosimlab.data.ports import CorporateActionKind, InstrumentRef, ProviderError
from foliosimlab.decisions.records import list_decisions
from foliosimlab.tax import engine as E
from foliosimlab.tax.engine import TaxEngine
from test_corporate_actions import INST, P, act, at, base_events, ledger, run_tax, sim_world

# base_events: lot 1 = 10 S @ 100 (cost 1000.00, Feb), lot 2 = 10 S @ 120 (cost 1200.00, Mar);
# cash 10000 - 2200 = 7800.00


def merger(**kw: Any) -> tuple[Any, int, dict[str, Any]]:
    args = {"instrument_id": "S", "new_instrument_id": "C", "ratio": D("1"), "currency": "EUR"}
    return (StockMerger, 4, {**args, **kw})


def new_lots(s: LedgerState) -> list[tuple[Any, ...]]:
    return [(x.quantity, x.cost, x.acquired_at.month) for x in s.lots if x.instrument_id == "C"]


def test_one_to_one_exchange_carries_cost_dates_and_order() -> None:
    _, s = ledger(*base_events(), merger())
    assert not [x for x in s.lots if x.instrument_id == "S"]
    assert new_lots(s) == [(D("10"), D("1000.00"), 2), (D("10"), D("1200.00"), 3)]
    assert s.cash == {"EUR": D("7800.00")} and s.realised == []


def test_ratio_with_fractional_cash_settlement() -> None:
    # 20 x 0.725 = 14.5 new shares -> 14 whole + 0.5 settled at 8.00 = 4.00 EUR;
    # lots 7.25 + 7.25, the half share is cut from the newest lot -> 7.25 + 6.75
    _, s = ledger(*base_events(), merger(ratio=D("0.725"), fraction_price=D("8")))
    assert new_lots(s) == [(D("7.25"), D("1000.00"), 2), (D("6.75"), D("1200.00"), 3)]
    assert s.cash == {"EUR": D("7804.00")}


def test_fraction_is_cut_from_the_newest_lot_and_cost_stays() -> None:
    ev = [
        (Deposit, 1, {"amount": Money(D("1000"), "EUR")}),
        (Buy_, 2, {"instrument_id": "S", "quantity": D("0.2"), "price": D("100"),
                   "currency": "EUR"}),
        (Buy_, 3, {"instrument_id": "S", "quantity": D("0.2"), "price": D("110"),
                   "currency": "EUR"}),
        (StockMerger, 4, {"instrument_id": "S", "new_instrument_id": "C", "ratio": D("3.5"),
                          "fraction_price": D("10"), "currency": "EUR"}),
    ]  # fmt: skip
    # 0.4 x 3.5 = 1.4 -> 1 whole + 0.4 settled (4.00); lots 0.7 + 0.7 -> 0.7 + 0.3
    _, s = ledger(*ev)
    assert new_lots(s) == [(D("0.7"), D("20.00"), 2), (D("0.3"), D("22.00"), 3)]
    assert s.cash == {"EUR": D("962.00")}  # 1000 - 20 - 22 + 4.00


def test_fraction_removing_a_whole_newest_lot_moves_its_cost() -> None:
    ev = [
        (Deposit, 1, {"amount": Money(D("1000"), "EUR")}),
        (Buy_, 2, {"instrument_id": "S", "quantity": D("1"), "price": D("100"),
                   "currency": "EUR"}),
        (Buy_, 3, {"instrument_id": "S", "quantity": D("0.1"), "price": D("100"),
                   "currency": "EUR"}),
        (StockMerger, 4, {"instrument_id": "S", "new_instrument_id": "C", "ratio": D("1"),
                          "fraction_price": D("10"), "currency": "EUR"}),
    ]  # fmt: skip
    # entitlement 1.1 -> whole 1, fraction 0.1 = the whole newest lot (cost 10.00) -> cost moves
    _, s = ledger(*ev)
    assert new_lots(s) == [(D("1"), D("110.00"), 2)]
    assert s.cash == {"EUR": D("891.00")}  # 1000 - 100 - 10 + 1.00


def test_cash_component_is_credited() -> None:
    _, s = ledger(*base_events(), merger(ratio=D("2"), cash_per_share=D("1.50")))
    # 20 old shares x 1.50 = 30.00; 40 new shares, cost unchanged
    assert new_lots(s) == [(D("20"), D("1000.00"), 2), (D("20"), D("1200.00"), 3)]
    assert s.cash == {"EUR": D("7830.00")}


def test_later_sale_uses_carried_cost_basis_and_fifo() -> None:
    sell = (Sell, 5, {"instrument_id": "C", "quantity": D("10"), "price": D("150"),
                      "currency": "EUR"})  # fmt: skip
    eng = run_tax(*base_events(), merger(), sell)
    # FIFO takes the oldest lot: proceeds 1500 - carried cost 1000 = 500 (< allowance 1000)
    s = eng.summary()
    assert s is not None and s.stock_pnl == D("500.00") and s.kapest == D(0)
    assert eng.flags == []
    big = (Sell, 5, {"instrument_id": "C", "quantity": D("20"), "price": D("200"),
                     "currency": "EUR"})  # fmt: skip
    s = run_tax(*base_events(), merger(), big).summary()
    # 4000 - 2200 = 1800; minus allowance 1000 = 800 -> KapESt 200.00, Soli 11.00
    assert s is not None and (s.stock_pnl, s.kapest, s.soli) == (
        D("1800.00"),
        D("200.00"),
        D("11.00"),
    )


def test_share_part_is_tax_neutral() -> None:
    s = run_tax(*base_events(), merger(ratio=D("0.725"), fraction_price=D("0"))).summary()
    assert s is not None and (s.stock_pnl, s.other_income, s.kapest) == (D(0), D(0), D(0))


def test_cash_component_is_income_under_abs_4a_satz_2() -> None:
    eng = run_tax(*base_events(), merger(cash_per_share=D("30")))
    s = eng.summary()
    # 20 x 30 = 600.00 income, inside the allowance 1000 -> no tax; not a stock gain
    assert s is not None and (s.stock_pnl, s.other_income, s.kapest) == (D(0), D("600.00"), D(0))
    assert eng.flags == []
    s = run_tax(*base_events(), merger(cash_per_share=D("100"))).summary()
    # 2000.00 - 1000 allowance = 1000 -> KapESt 250.00, Soli 13.75 (5.5 %)
    assert s is not None and (s.other_income, s.kapest, s.soli) == (
        D("2000.00"),
        D("250.00"),
        D("13.75"),
    )


def test_fund_or_foreign_lots_are_flagged() -> None:
    etf = Instrument("ETF", InstrumentType.ETF, "EUR")
    eng = TaxEngine(P, {**INST, "ETF": etf})
    pre: list[LedgerEvent] = [
        Deposit(portfolio_id=P, sequence=1, event_time=at(1), amount=Money(D("1000"), "EUR")),
    ]
    pre.append(Buy(portfolio_id=P, sequence=2, event_time=at(2), instrument_id="S",
                   quantity=D("1"), price=D("10"), currency="EUR"))  # fmt: skip
    m = StockMerger(portfolio_id=P, sequence=3, event_time=at(4), instrument_id="S",
                    new_instrument_id="ETF", ratio=D("1"), currency="EUR")  # fmt: skip
    eng.run([*pre, m])
    assert E.STOCK_MERGER_CONDITIONS in [f.code for f in eng.flags]

    usd = [
        Deposit(portfolio_id=P, sequence=1, event_time=at(1), amount=Money(D("1000"), "USD")),
        Buy(portfolio_id=P, sequence=2, event_time=at(2), instrument_id="USD",
            quantity=D("1"), price=D("10"), currency="USD"),
        StockMerger(portfolio_id=P, sequence=3, event_time=at(4), instrument_id="USD",
                    new_instrument_id="C", ratio=D("1"), currency="USD"),
    ]  # fmt: skip
    eng = TaxEngine(P, INST)
    eng.run(usd)
    assert [f.code for f in eng.flags] == [E.STOCK_MERGER_CONDITIONS]


@pytest.mark.parametrize(
    "bad",
    [{"ratio": D("0")}, {"cash_per_share": D("-1")}, {"new_instrument_id": "S"},
     {"ratio": D("0.725")},  # fraction without price
     {"currency": "USD"}],
)  # fmt: skip
def test_validation(bad: dict[str, Any]) -> None:
    with pytest.raises(LedgerError):
        ledger(*base_events(), merger(**bad))


def test_without_position_is_rejected() -> None:
    with pytest.raises(LedgerError):
        ledger((Deposit, 1, {"amount": Money(D("1"), "EUR")}), merger())


def test_replay_is_deterministic() -> None:
    events, s = ledger(*base_events(), merger(ratio=D("0.725"), fraction_price=D("8")))
    assert LedgerState.replay(P, events).to_dict() == s.to_dict()


# -- csv -------------------------------------------------------------------------------------
def test_csv_stock_merger_and_validation(tmp_path: Path) -> None:
    bars = tmp_path / "b.csv"
    bars.write_text("date,close\n2024-01-02,10\n")
    csv = tmp_path / "a.csv"
    csv.write_text(
        "date,kind,value,child_instrument,cost_share,cash_per_share,fraction_price\n"
        "2024-02-05,stock_merger,0.725,C,,1.5,8\n"
    )
    prov = CsvProvider(InstrumentRef("S", "EUR"), bars, csv)
    (a,) = prov.corporate_actions("S", date(2024, 1, 1), date(2024, 12, 31))
    assert (a.kind, a.value, a.child_instrument_id, a.cash_per_share, a.fraction_price) == (
        CorporateActionKind.STOCK_MERGER,
        D("0.725"),
        "C",
        D("1.5"),
        D("8"),
    )
    csv.write_text("date,kind,value\n2024-02-05,stock_merger,1\n")
    with pytest.raises(ProviderError) as ei:
        prov.corporate_actions("S", date(2024, 1, 1), date(2024, 12, 31))
    assert ei.value.key == "data.csv.bad_stock_merger"


# -- simulation ------------------------------------------------------------------------------
def test_sim_applies_stock_merger_and_carries_cost(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [act(CorporateActionKind.STOCK_MERGER, date(2024, 2, 5), "0.5",
                                 child_instrument_id="C", fraction_price=D("4"))])  # fmt: skip
    w.sim.advance("p")
    st = w.ledger.state("p")
    # 99.9 S (cost 999.00 + 1.00 buy fee, § 20 Abs. 4 EStG) x 0.5 = 49.95 C
    # -> 49 whole, 0.95 settled at 4.00 = 3.80
    c = [x for x in st.lots if x.instrument_id == "C"]
    assert [(x.quantity, x.cost) for x in c] == [(D("49"), D("1000.00"))]
    d = [x for x in list_decisions(w.engine, "p") if x.kind == "stock_merger"]
    assert [(x.outcome, x.reason_key) for x in d] == [("executed", None)]
    ev = w.ledger.events("p")
    assert any(isinstance(e, StockMerger) for e in ev)
    assert w.sim.advance("p").days == 0  # replay incl. tax engine with the new instrument
    assert LedgerState.replay("p", ev).to_dict() == st.to_dict()


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"child_instrument_id": "C"}, "stock_merger_data_incomplete"),  # fraction w/o price
        ({"fraction_price": D("4")}, "stock_merger_data_incomplete"),  # no target
        ({"child_instrument_id": "NOPE", "fraction_price": D("4")}, "new_instrument_unknown"),
    ],
)
def test_sim_rejects_incomplete_merger_visibly(
    tmp_path: Path, kw: dict[str, Any], reason: str
) -> None:
    w = sim_world(tmp_path, [act(CorporateActionKind.STOCK_MERGER, date(2024, 2, 5), "0.5", **kw)])
    w.sim.advance("p")
    assert not any(isinstance(e, StockMerger) for e in w.ledger.events("p"))
    d = [x for x in list_decisions(w.engine, "p") if x.kind == "stock_merger"]
    assert [(x.outcome, x.reason_key) for x in d] == [("rejected", reason)]
