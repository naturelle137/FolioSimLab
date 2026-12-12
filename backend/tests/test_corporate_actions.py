"""Spin-off, delisting and cash merger: ledger, tax and simulation golden tests.

All fixtures are synthetic; expected numbers are hand-computed in the comments.
"""

from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.core.events import (
    Buy,
    CashMerger,
    Delisting,
    Deposit,
    LedgerEvent,
    Sell,
    SpinOff,
    TaxPaid,
)
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.core.ledger import LedgerError, LedgerState
from foliosimlab.core.money import Money
from foliosimlab.data.csv_import import CsvProvider
from foliosimlab.data.ports import (
    CorporateAction,
    CorporateActionKind,
    InstrumentRef,
    ProviderError,
)
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import SimConfig
from foliosimlab.tax import engine as E
from foliosimlab.tax.engine import TaxEngine
from test_sim import NOW, bars, world

P = "p"
INST = {
    "S": Instrument("S", InstrumentType.STOCK, "EUR"),
    "C": Instrument("C", InstrumentType.STOCK, "EUR"),
    "USD": Instrument("USD", InstrumentType.STOCK, "USD"),
}


def at(m: int, d: int = 1, y: int = 2024) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


def ledger(*specs: Any) -> tuple[list[LedgerEvent], LedgerState]:
    """Events from (class, month, kwargs); sequences assigned in order."""
    events = [
        cls(portfolio_id=P, sequence=i, event_time=at(m), **kw)
        for i, (cls, m, kw) in enumerate(specs, 1)
    ]
    return events, LedgerState.replay(P, events)


def base_events() -> list[Any]:
    return [
        (Deposit, 1, {"amount": Money(D("10000"), "EUR")}),
        (Buy, 2, {"instrument_id": "S", "quantity": D("10"), "price": D("100"), "currency": "EUR"}),
        (Buy, 3, {"instrument_id": "S", "quantity": D("10"), "price": D("120"), "currency": "EUR"}),
    ]


def spin(**kw: Any) -> tuple[Any, int, dict[str, Any]]:
    args = {"instrument_id": "S", "child_instrument_id": "C", "ratio": D("0.5"),
            "cost_share": D("0.25")}  # fmt: skip
    return (SpinOff, 4, {**args, **kw})


def test_spin_off_splits_cost_basis_per_lot_and_keeps_acquisition_dates() -> None:
    _, s = ledger(*base_events(), spin())
    # lot1: 10 @ 100 = 1000 -> child 250 / parent 750, child qty 5
    # lot2: 10 @ 120 = 1200 -> child 300 / parent 900, child qty 5
    parent = [(x.quantity, x.cost) for x in s.lots if x.instrument_id == "S"]
    child = [(x.quantity, x.cost, x.acquired_at.month) for x in s.lots if x.instrument_id == "C"]
    assert parent == [(D("10"), D("750.00")), (D("10"), D("900.00"))]
    assert child == [(D("5"), D("250.00"), 2), (D("5"), D("300.00"), 3)]
    assert s.cash["EUR"] == D("7800.00") and not s.realised  # no cash flow, nothing realised
    assert len({x.lot_id for x in s.lots}) == 4


def test_chained_spin_offs_keep_lot_ids_unique() -> None:
    # S -> C, then C -> S, then S -> C again: children of children must not collide
    back = (SpinOff, 5, {"instrument_id": "C", "child_instrument_id": "S", "ratio": D("1"),
                         "cost_share": D("0.5")})  # fmt: skip
    again = (SpinOff, 6, {"instrument_id": "S", "child_instrument_id": "C", "ratio": D("1"),
                          "cost_share": D("0.5")})  # fmt: skip
    _, s = ledger(*base_events(), spin(), back, again)
    assert len({x.lot_id for x in s.lots}) == len(s.lots) == 10  # 2 + 2 + 2 + 4
    assert sum((x.cost for x in s.lots), D(0)) == D("2200.00")  # basis only moves


def test_spin_off_child_sells_fifo_by_acquisition_date() -> None:
    sell: Any = (Sell, 5, {"instrument_id": "C", "quantity": D("6"), "price": D("60"),
                      "currency": "EUR"})  # fmt: skip
    _, s = ledger(*base_events(), spin(), sell)
    # 5 from lot1 (cost 250), 1 from lot2 (cost 300/5 = 60); proceeds 360 split 300 / 60
    assert [(r.quantity, r.cost, r.proceeds) for r in s.realised] == [
        (D("5"), D("250.00"), D("300.00")),
        (D("1"), D("60.00"), D("60.00")),
    ]


@pytest.mark.parametrize(
    "bad",
    [{"ratio": D("0")}, {"cost_share": D("1.01")}, {"cost_share": D("-0.1")},
     {"child_instrument_id": "S"}],
)  # fmt: skip
def test_spin_off_validation(bad: dict[str, Any]) -> None:
    with pytest.raises(LedgerError):
        ledger(*base_events(), spin(**bad))


def test_spin_off_without_position_is_rejected() -> None:
    with pytest.raises(LedgerError):
        ledger(spin())


def test_delisting_with_settlement_price_realises_all_lots() -> None:
    ev = (Delisting, 4, {"instrument_id": "S", "settlement_price": D("50"), "currency": "EUR"})
    _, s = ledger(*base_events(), ev)
    # 20 sh x 50 = 1000 proceeds; cost 2200; loss 1200; cash 7800 + 1000
    assert s.positions() == {} and s.cash["EUR"] == D("8800.00")
    assert s.realised_pnl() == {"EUR": D("-1200.00")}


def test_worthless_delisting_and_cash_merger() -> None:
    worthless = (Delisting, 4, {"instrument_id": "S", "settlement_price": D("0"),
                                "currency": "EUR"})  # fmt: skip
    _, s = ledger(*base_events(), worthless)
    assert s.cash["EUR"] == D("7800.00") and s.realised_pnl() == {"EUR": D("-2200.00")}
    merger = (CashMerger, 4, {"instrument_id": "S", "cash_per_share": D("130.50"),
                              "currency": "EUR"})  # fmt: skip
    _, s = ledger(*base_events(), merger)
    # 20 x 130.50 = 2610; gain 410
    assert s.cash["EUR"] == D("10410.00") and s.realised_pnl() == {"EUR": D("410.00")}


def test_closing_actions_need_a_position_and_non_negative_price() -> None:
    with pytest.raises(LedgerError):
        ledger((CashMerger, 1, {"instrument_id": "S", "cash_per_share": D("1"),
                                "currency": "EUR"}))  # fmt: skip
    with pytest.raises(LedgerError):
        ledger(
            *base_events(),
            (Delisting, 4, {"instrument_id": "S", "settlement_price": D("-1"), "currency": "EUR"}),
        )


def run_tax(*specs: Any) -> TaxEngine:
    events, _ = ledger(*specs)
    eng = TaxEngine(P, INST)
    eng.run(events)
    return eng


def test_spin_off_is_tax_neutral_without_flags() -> None:
    eng = run_tax(*base_events(), spin())
    s = eng.summary()
    assert s is not None and (s.stock_pnl, s.other_income, s.kapest) == (D(0), D(0), D(0))
    assert eng.flags == []


def test_spin_off_of_fund_or_foreign_lots_is_flagged() -> None:
    usd = [
        (Deposit, 1, {"amount": Money(D("10000"), "USD")}),
        (Buy, 2, {"instrument_id": "USD", "quantity": D("1"), "price": D("10"), "currency": "USD"}),
    ]
    events, _ = ledger(*usd)
    sp = SpinOff(portfolio_id=P, sequence=3, event_time=at(4), instrument_id="USD",
                 child_instrument_id="C", ratio=D("1"), cost_share=D("0.5"))  # fmt: skip
    eng = TaxEngine(P, INST)
    eng.run([*events, sp])
    assert [f.code for f in eng.flags] == [E.SPIN_OFF_CONDITIONS]


def test_delisting_loss_fills_the_stock_loss_pot_without_flag() -> None:
    ev = (Delisting, 4, {"instrument_id": "S", "settlement_price": D("0"), "currency": "EUR"})
    eng = run_tax(*base_events(), ev)
    s = eng.summary()
    # loss 2200 in the stock pot (§ 20 Abs. 6 Satz 4 EStG): no tax, carried forward
    assert s is not None and s.stock_pnl == D("-2200.00") and s.kapest == D(0)
    assert eng.flags == []


@pytest.mark.parametrize(("year", "allowance"), [(2021, D("801")), (2025, D("1000"))])
def test_worthless_loss_above_20000_offsets_fully_without_flag(year: int, allowance: D) -> None:
    """§ 20 Abs. 6 Satz 6 EStG cap repealed (JStG 2024, BGBl. 2024 I Nr. 387; § 52 Abs. 28 EStG).

    Hand-computed: loss S 300 x 100 = 30,000 (> 20,000 cap); gain C 100 x (600 - 100) = 50,000;
    net stock pot 20,000; taxable 20,000 - allowance; KapESt 25 %.
    """
    spec: list[Any] = [
        (Deposit, 1, {"amount": Money(D("100000"), "EUR")}),
        (
            Buy,
            2,
            {"instrument_id": "S", "quantity": D("300"), "price": D("100"), "currency": "EUR"},
        ),
        (
            Buy,
            2,
            {"instrument_id": "C", "quantity": D("100"), "price": D("100"), "currency": "EUR"},
        ),
    ]
    sell: Any = (Sell, 5, {"instrument_id": "C", "quantity": D("100"), "price": D("600"),
                      "currency": "EUR"})  # fmt: skip
    worthless: Any = (Delisting, 6, {"instrument_id": "S", "settlement_price": D("0"),
                                "currency": "EUR"})  # fmt: skip
    events = [
        cls(portfolio_id=P, sequence=i, event_time=at(m, 1, year), **kw)
        for i, (cls, m, kw) in enumerate([*spec, sell, worthless], 1)
    ]
    eng = TaxEngine(P, INST)
    eng.run(events)
    s = eng.summary()
    assert s is not None and s.stock_pnl == D("20000.00")
    assert s.kapest == (D("20000") - allowance) * D("0.25")
    assert eng.flags == []
    replay = TaxEngine(P, INST)
    replay.run(events)
    assert replay.summary() == s


def test_cash_merger_gain_is_taxed_like_a_sale() -> None:
    ev = (CashMerger, 4, {"instrument_id": "S", "cash_per_share": D("130.50"),
                          "currency": "EUR"})  # fmt: skip
    eng = run_tax(*base_events(), ev)
    s = eng.summary()
    # gain 410; allowance 1000 (2024) -> taxable 0
    assert s is not None and s.stock_pnl == D("410.00") and s.kapest == D(0)
    big = (CashMerger, 4, {"instrument_id": "S", "cash_per_share": D("200"), "currency": "EUR"})
    s = run_tax(*base_events(), big).summary()
    # gain 4000 - 2200 = 1800; minus 1000 allowance = 800; KapESt 200.00, Soli 11.00
    assert s is not None and (s.stock_pnl, s.kapest, s.soli) == (
        D("1800.00"),
        D("200.00"),
        D("11.00"),
    )


# -- simulation ------------------------------------------------------------------------------
def sim_world(tmp_path: Path, kinds: list[tuple[date, CorporateAction]]) -> Any:
    w = world(tmp_path, ("S", "C"))
    days = {date(2024, 1, 4): "10.00", date(2024, 2, 5): "10.00", date(2024, 3, 4): "10.00"}
    bars(w, "S", days)
    bars(w, "C", {d: "4.00" for d in days})
    w.store.write_actions([a for _, a in kinds], NOW)
    cfg = SimConfig(("S",), date(2024, 1, 1), D("1000"), strategy={
        "kind": "target_weights", "weights": {"S": "1"}})  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    return w


def act(
    kind: CorporateActionKind, day: date, value: str, **kw: Any
) -> tuple[date, CorporateAction]:
    return day, CorporateAction("S", day, kind, D(value), "t", f"t:{day}", **kw)


def test_sim_applies_spin_off_then_cash_merger_on_effective_dates(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [
        act(CorporateActionKind.SPIN_OFF, date(2024, 2, 5), "0.5",
            child_instrument_id="C", cost_share=D("0.2")),
        act(CorporateActionKind.CASH_MERGER, date(2024, 3, 4), "12"),
    ])  # fmt: skip
    w.sim.advance("p")
    st = w.ledger.state("p")
    # 1000 at 10, fee 1.00 -> 99.9 shares cost 999.00 + 1.00 buy fee = 1000.00;
    # spin-off 49.95 C (cost 200.00);
    # merger 99.9 x 12 = 1198.80 vs parent cost 800.00 -> pnl 398.80; the target-weight
    # strategy then reinvests the proceeds the same day: (1198.80 - 1.00 fee) / 10 = 119.78
    assert st.positions() == {"C": D("49.95"), "S": D("119.78")}
    assert [x.cost for x in st.lots if x.instrument_id == "C"] == [D("200.00")]
    assert st.realised_pnl() == {"EUR": D("398.80")}
    kinds = [(d.kind, d.outcome) for d in list_decisions(w.engine, "p")
             if d.kind in ("spin_off", "cash_merger")]  # fmt: skip
    assert kinds == [("spin_off", "executed"), ("cash_merger", "executed")]
    # continuation after replay (child instrument must be rebuilt for the tax engine)
    assert w.sim.advance("p").days == 0
    events = w.ledger.events("p")
    assert any(isinstance(e, SpinOff) for e in events)
    assert LedgerState.replay("p", events).to_dict() == st.to_dict()


def test_sim_delisting_worthless_and_idempotent(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [act(CorporateActionKind.DELISTING, date(2024, 2, 5), "0")])
    w.sim.advance("p")
    st = w.ledger.state("p")
    assert st.positions() == {} and st.realised_pnl() == {"EUR": D("-1000.00")}
    assert not any(isinstance(e, TaxPaid) for e in w.ledger.events("p"))
    assert len([e for e in w.ledger.events("p") if isinstance(e, Delisting)]) == 1


def test_sim_spin_off_with_missing_cost_share_is_rejected_visibly(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [act(CorporateActionKind.SPIN_OFF, date(2024, 2, 5), "0.5",
                                 child_instrument_id="C")])  # fmt: skip
    w.sim.advance("p")
    assert not any(isinstance(e, SpinOff) for e in w.ledger.events("p"))
    d = [x for x in list_decisions(w.engine, "p") if x.kind == "spin_off"]
    assert [(x.outcome, x.reason_key) for x in d] == [("rejected", "spin_off_data_incomplete")]


def test_sim_spin_off_to_unregistered_child_is_rejected(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [act(CorporateActionKind.SPIN_OFF, date(2024, 2, 5), "0.5",
                                 child_instrument_id="NOPE", cost_share=D("0.2"))])  # fmt: skip
    w.sim.advance("p")
    d = [x for x in list_decisions(w.engine, "p") if x.kind == "spin_off"]
    assert [x.reason_key for x in d] == ["child_instrument_unknown"]


# -- data ------------------------------------------------------------------------------------
def test_csv_accepts_new_action_kinds_and_store_roundtrips(tmp_path: Path) -> None:
    csv = tmp_path / "a.csv"
    csv.write_text(
        "date,kind,value,child_instrument,cost_share\n"
        "2024-02-05,spin_off,0.5,C,0.2\n"
        "2024-03-04,cash_merger,12,,\n"
        "2024-03-05,delisting,0,,\n"
    )
    ref = InstrumentRef("S", "EUR")
    prov = CsvProvider(ref, tmp_path / "unused.csv", csv)
    got = prov.corporate_actions("S", date(2024, 1, 1), date(2024, 12, 31))
    assert [a.kind.value for a in got] == ["spin_off", "cash_merger", "delisting"]
    assert (got[0].child_instrument_id, got[0].cost_share) == ("C", D("0.2"))
    store = MarketStore(tmp_path)
    store.write_actions(got, NOW)
    assert store.corporate_actions("S", date(2024, 12, 31)) == got


def test_csv_spin_off_without_cost_share_is_rejected(tmp_path: Path) -> None:
    csv = tmp_path / "a.csv"
    csv.write_text("date,kind,value,child_instrument\n2024-02-05,spin_off,0.5,C\n")
    prov = CsvProvider(InstrumentRef("S", "EUR"), tmp_path / "x.csv", csv)
    with pytest.raises(ProviderError):
        prov.corporate_actions("S", date(2024, 1, 1), date(2024, 12, 31))
