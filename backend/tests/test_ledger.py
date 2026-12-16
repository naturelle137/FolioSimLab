"""Ledger golden tests (hand-computed) and invariants."""

import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import (
    Buy,
    Deposit,
    DividendPaid,
    Fee,
    InterestPaid,
    LedgerEvent,
    Sell,
    Split,
    TaxPaid,
    TaxRefund,
    Withdrawal,
)
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType, Portfolio
from foliosimlab.core.ledger import LedgerError, LedgerState
from foliosimlab.core.money import Money

P = "p1"


def t(month: int, day: int = 1) -> datetime:
    return datetime(2024, month, day, 10, tzinfo=UTC)


def eur(x: str) -> Money:
    return Money(D(x), "EUR")


def make_service(tmp_path: Path, allow_negative_cash: bool = False) -> LedgerService:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    svc = LedgerService(engine)
    svc.create_portfolio(
        Portfolio(P, "Test", t(1), date(2024, 1, 1), allow_negative_cash=allow_negative_cash)
    )
    svc.add_instrument(Instrument("A", InstrumentType.STOCK, "EUR", isin="DE0000000001"))
    svc.add_instrument(
        Instrument("ETF", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY, ticker="E")
    )
    return svc


@pytest.fixture
def svc(tmp_path: Path) -> LedgerService:
    return make_service(tmp_path)


def buy(when: datetime, qty: str, price: str, inst: str = "A") -> Buy:
    return Buy(portfolio_id=P, event_time=when, instrument_id=inst, quantity=D(qty),
               price=D(price), currency="EUR")  # fmt: skip


def sell(when: datetime, qty: str, price: str, inst: str = "A") -> Sell:
    return Sell(portfolio_id=P, event_time=when, instrument_id=inst, quantity=D(qty),
                price=D(price), currency="EUR")  # fmt: skip


def deposit(when: datetime, amount: str) -> Deposit:
    return Deposit(portfolio_id=P, event_time=when, amount=eur(amount))


def test_golden_fifo_partial_sell_split_dividend(svc: LedgerService) -> None:
    svc.record(
        [
            deposit(t(1), "10000.00"),
            buy(t(1, 2), "10", "100.00"),  # cost 1000.00
            buy(t(2), "10", "120.00"),  # cost 1200.00
            sell(t(3), "15", "150.00"),  # proceeds 2250.00
        ]
    )
    s = svc.state(P)
    # cash: 10000 - 1000 - 1200 + 2250
    assert s.cash == {"EUR": D("10050.00")}
    # lot 1 fully consumed: cost 1000, proceeds 2250*10/15 = 1500, pnl 500
    # lot 2 half consumed:  cost 1200*5/10 = 600, proceeds 750, pnl 150
    assert [(r.lot_id, r.quantity, r.cost, r.proceeds, r.pnl) for r in s.realised] == [
        (2, D("10"), D("1000.00"), D("1500.00"), D("500.00")),
        (3, D("5"), D("600.00"), D("750.00"), D("150.00")),
    ]
    assert [(x.lot_id, x.quantity, x.cost) for x in s.lots] == [(3, D("5"), D("600.00"))]
    assert s.realised_pnl() == {"EUR": D("650.00")}

    # 4:1 split: quantity x4, cost basis unchanged
    svc.record(
        [Split(portfolio_id=P, event_time=t(4), instrument_id="A", numerator=4, denominator=1)]
    )
    s = svc.state(P)
    assert [(x.quantity, x.cost) for x in s.lots] == [(D("20"), D("600.00"))]
    assert s.position("A") == D("20")

    # dividend 10.00 gross, 1.50 foreign withholding tax, 8.50 net
    svc.record(
        [
            DividendPaid(portfolio_id=P, event_time=t(5), instrument_id="A", gross=eur("10.00"),
                         withholding=eur("1.50"), net=eur("8.50")),
            sell(t(6), "20", "40.00"),  # 800.00, pnl 200.00
        ]
    )  # fmt: skip
    s = svc.state(P)
    assert s.cash == {"EUR": D("10858.50")}  # 10050 + 8.50 + 800
    assert s.lots == []
    assert s.realised_pnl() == {"EUR": D("850.00")}


def test_golden_rounding_reconciles_to_the_cent(svc: LedgerService) -> None:
    svc.record(
        [
            deposit(t(1), "1000.00"),
            buy(t(1, 2), "3", "33.333"),  # 99.999 -> 100.00
            sell(t(2), "1", "40.00"),  # cost 100*1/3 = 33.33 (half-even), left 66.67
        ]
    )
    s = svc.state(P)
    assert [(x.quantity, x.cost) for x in s.lots] == [(D("2"), D("66.67"))]
    svc.record([sell(t(3), "2", "10.00")])  # takes the remaining cost exactly
    r = svc.state(P).realised
    assert [x.cost for x in r] == [D("33.33"), D("66.67")]
    assert sum(x.cost for x in r) == D("100.00")


def test_cash_flow_events(svc: LedgerService) -> None:
    svc.record(
        [
            deposit(t(1), "1000.00"),
            Withdrawal(portfolio_id=P, event_time=t(1, 2), amount=eur("100.00")),
            Fee(portfolio_id=P, event_time=t(1, 3), amount=eur("1.00"), instrument_id="A"),
            InterestPaid(portfolio_id=P, event_time=t(1, 4), amount=eur("2.50")),
            TaxPaid(portfolio_id=P, event_time=t(1, 5), amount=eur("26.38"), kind="kapest"),
            TaxRefund(portfolio_id=P, event_time=t(1, 6), amount=eur("6.38")),
        ]
    )
    assert svc.state(P).cash == {"EUR": D("881.50")}  # 1000-100-1+2.50-26.38+6.38


def test_as_of_replays_history(svc: LedgerService) -> None:
    svc.record([deposit(t(1), "100.00"), buy(t(2), "1", "40.00"), sell(t(3), "1", "50.00")])
    assert svc.state(P, t(1)).cash == {"EUR": D("100.00")}
    assert svc.state(P, t(2)).position("A") == D("1")
    assert svc.state(P, t(3)).cash == {"EUR": D("110.00")}
    assert svc.state(P, datetime(2023, 1, 1, tzinfo=UTC)).cash == {}


def test_sequence_and_metadata_roundtrip(svc: LedgerService) -> None:
    ev = Deposit(portfolio_id=P, event_time=t(1), amount=eur("5.00"), causation_id="c1",
                 decision_id="d1", data_ref="obs:1")  # fmt: skip
    out = svc.record([ev, deposit(t(2), "1.00")])
    assert [e.sequence for e in out] == [1, 2]
    assert svc.events(P)[0] == out[0]
    assert svc.events(P)[0].decision_id == "d1"


# -- invariants -----------------------------------------------------------------
@pytest.mark.parametrize(
    "events",
    [
        [Withdrawal(portfolio_id=P, event_time=t(1), amount=eur("1.01"))],  # negative cash
        [deposit(t(1), "10.00"), buy(t(2), "1", "11.01")],  # overspend
        [deposit(t(1), "100.00"), sell(t(2), "1", "10.00")],  # short
        [deposit(t(1), "100.00"), buy(t(2), "1", "10.00"), sell(t(3), "2", "10.00")],  # oversell
        [deposit(t(1), "0.00")],
        [deposit(t(1), "1.005")],  # not cent-exact
        [deposit(t(2), "1.00"), deposit(t(1), "1.00")],  # time backwards
        [deposit(t(1), "100.00"), buy(t(2), "1", "10.00", inst="NOPE")],
        [Split(portfolio_id=P, event_time=t(1), instrument_id="A", numerator=0, denominator=1)],
        [
            DividendPaid(portfolio_id=P, event_time=t(1), instrument_id="A", gross=eur("10.00"),
                         withholding=eur("1.00"), net=eur("8.00"))
        ],  # gross - withholding != net
        [Deposit(portfolio_id=P, event_time=datetime(2024, 1, 1), amount=eur("1.00"))],  # naive
    ],
)  # fmt: skip
def test_invalid_events_rejected_atomically(svc: LedgerService, events: list[LedgerEvent]) -> None:
    with pytest.raises(LedgerError):
        svc.record([deposit(t(1), "1.00"), *events])
    # all-or-nothing: the valid first event of the failed batch is not stored either
    assert svc.events(P) == []


def test_negative_cash_allowed_when_explicit(tmp_path: Path) -> None:
    svc = make_service(tmp_path, allow_negative_cash=True)
    svc.record([buy(t(1), "1", "10.00")])
    assert svc.state(P).cash == {"EUR": D("-10.00")}


def test_events_are_immutable_in_the_database(svc: LedgerService) -> None:
    svc.record([deposit(t(1), "1.00")])
    with svc.engine.begin() as c, pytest.raises(Exception, match="immutable"):
        c.execute(text("UPDATE ledger_event SET type='Withdrawal'"))
    with svc.engine.begin() as c, pytest.raises(Exception, match="immutable"):
        c.execute(text("DELETE FROM ledger_event"))


def test_rebuild_restores_dropped_derived_state(svc: LedgerService, tmp_path: Path) -> None:
    svc.record([deposit(t(1), "100.00"), buy(t(2), "2", "10.00"), sell(t(3), "1", "12.00")])
    before = svc.state(P).to_dict()
    with sqlite3.connect(tmp_path / "foliosimlab.sqlite") as c:
        for tbl in ("ledger_cash", "ledger_lot", "ledger_realised"):
            c.execute(f"DELETE FROM {tbl}")
    assert svc.rebuild(P).to_dict() == before
    assert svc.state(P).to_dict() == before


def test_order_fees_enter_lot_cost_and_proceeds() -> None:
    """Buy fee raises the lot cost, sell fee lowers proceeds pro rata (§ 20 Abs. 4 EStG)."""
    t = datetime(2024, 1, 2, tzinfo=UTC)
    seq = iter(range(1, 20))

    def ev(cls: Any, **kw: Any) -> Any:
        return cls(portfolio_id="p", sequence=next(seq), event_time=t, **kw)

    st = LedgerState("p")

    def m(x: str) -> Money:
        return Money(D(x), "EUR")

    st.apply(ev(Deposit, amount=m("5000")))
    st.apply(ev(Buy, instrument_id="A", quantity=D(3), price=D(100), currency="EUR"))
    st.apply(ev(Fee, amount=m("1.00"), instrument_id="A"))
    st.apply(ev(Buy, instrument_id="A", quantity=D(3), price=D(100), currency="EUR"))
    st.apply(ev(Fee, amount=m("1.00"), instrument_id="A"))
    st.apply(ev(Fee, amount=m("2.00")))  # custody: cash only
    assert [x.cost for x in st.lots] == [D("301.00"), D("301.00")]
    st.apply(ev(Sell, instrument_id="A", quantity=D(4), price=D(110), currency="EUR"))
    st.apply(ev(Fee, amount=m("1.00"), instrument_id="A"))
    # proceeds 440.00 split 3/4 : 1/4 = 330 / 110; fee 1.00 split 0.75 (half-even) / 0.25
    assert [r.proceeds for r in st.realised] == [D("329.25"), D("109.75")]
    assert st.fee_attributed
    # cash: 5000 - 600 - 1 - 1 - 2 (custody) + 440 - 1
    assert st.cash["EUR"] == D("4835.00")
