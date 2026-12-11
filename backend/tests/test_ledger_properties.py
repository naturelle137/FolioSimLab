"""Property tests: replay equals incremental state; cash and lots reconcile to the cent."""

import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from foliosimlab.core.events import (
    Buy,
    CashMerger,
    Delisting,
    Deposit,
    DividendPaid,
    Fee,
    LedgerEvent,
    Sell,
    SpinOff,
    Split,
    TaxPaid,
    Withdrawal,
)
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import Money, round_cents
from test_ledger import P, make_service

INSTRUMENTS = ["A", "ETF"]
EPOCH = datetime(2024, 1, 1, tzinfo=UTC)


@st.composite
def valid_events(draw: st.DrawFn) -> list[LedgerEvent]:
    """Random sequences that are valid by construction (tracked with a running state)."""
    state = LedgerState(P)
    events: list[LedgerEvent] = []
    when = EPOCH
    for _ in range(draw(st.integers(1, 40))):
        when += timedelta(hours=draw(st.integers(0, 72)))
        common: dict[str, Any] = {
            "portfolio_id": P,
            "event_time": when,
            "sequence": state.last_sequence + 1,
        }
        cash = state.cash.get("EUR", D(0))
        inst = draw(st.sampled_from(INSTRUMENTS))
        held = state.position(inst)
        kind = draw(
            st.sampled_from(
                ["dep", "wd", "buy", "sell", "fee", "div", "split", "tax", "spin", "close"]
            )
        )

        def cents(hi: int) -> D:
            return D(draw(st.integers(1, hi))) / 100

        e: LedgerEvent | None = None
        if kind == "dep":
            e = Deposit(**common, amount=Money(cents(10_000_000), "EUR"))
        elif kind == "wd" and cash >= D("0.01"):
            e = Withdrawal(**common, amount=Money(cents(int(cash * 100)), "EUR"))
        elif kind == "fee" and cash >= D("0.01"):
            e = Fee(**common, amount=Money(cents(int(cash * 100)), "EUR"))
        elif kind == "tax" and cash >= D("0.01"):
            e = TaxPaid(**common, amount=Money(cents(int(cash * 100)), "EUR"))
        elif kind == "buy":
            qty = D(draw(st.integers(1, 100_000))) / 1000
            price = D(draw(st.integers(1, 1_000_000))) / 10000
            if round_cents(qty * price) <= cash:
                e = Buy(**common, instrument_id=inst, quantity=qty, price=price, currency="EUR")
        elif kind == "sell" and held > 0:
            frac = D(draw(st.integers(1, 100))) / 100
            qty = min(held, (held * frac).quantize(D("1e-6")) or held)
            price = D(draw(st.integers(1, 1_000_000))) / 10000
            e = Sell(**common, instrument_id=inst, quantity=qty, price=price, currency="EUR")
        elif kind == "div" and held > 0:
            g = cents(100_000)
            w = round_cents(g * D(draw(st.integers(0, 30))) / 100)
            e = DividendPaid(**common, instrument_id=inst, gross=Money(g, "EUR"),
                             withholding=Money(w, "EUR"), net=Money(g - w, "EUR"))  # fmt: skip
        elif kind == "split":
            e = Split(**common, instrument_id=inst, numerator=draw(st.integers(1, 5)),
                      denominator=draw(st.integers(1, 5)))  # fmt: skip
        elif kind == "spin" and held > 0:
            child = next(i for i in INSTRUMENTS if i != inst)
            e = SpinOff(**common, instrument_id=inst, child_instrument_id=child,
                        ratio=D(draw(st.integers(1, 30))) / 10,
                        cost_share=D(draw(st.integers(0, 100))) / 100)  # fmt: skip
        elif kind == "close" and held > 0:
            price = D(draw(st.integers(0, 1_000_000))) / 10000
            if draw(st.booleans()):
                e = Delisting(**common, instrument_id=inst, settlement_price=price, currency="EUR")
            else:
                e = CashMerger(**common, instrument_id=inst, cash_per_share=price, currency="EUR")
        if e is not None:
            state.apply(e)
            events.append(e)
    return events


def check_reconciliation(events: list[LedgerEvent], s: LedgerState) -> None:
    """Independent re-computation of cash and lot totals from the raw events."""
    cash = D(0)
    bought = D(0)
    proceeds = D(0)
    for e in events:
        match e:
            case Deposit(amount=a):
                cash += a.amount
            case Withdrawal(amount=a) | Fee(amount=a) | TaxPaid(amount=a):
                cash -= a.amount
            case DividendPaid(net=n):
                cash += n.amount
            case Buy():
                c = round_cents(e.quantity * e.price)
                cash -= c
                bought += c
            case Sell():
                p = round_cents(e.quantity * e.price)
                cash += p
                proceeds += p
            case Delisting() | CashMerger():
                # quantity is the whole position (golden tests pin the exact amounts)
                p = sum((r.proceeds for r in s.realised if r.sell_sequence == e.sequence), D(0))
                cash += p
                proceeds += p
    assert s.cash.get("EUR", D(0)) == cash
    assert cash >= 0
    realised_cost = sum((r.cost for r in s.realised), D(0))
    open_cost = sum((x.cost for x in s.lots), D(0))
    assert open_cost + realised_cost == bought  # lots reconcile to the cent
    assert sum((r.proceeds for r in s.realised), D(0)) == proceeds
    assert all(x.quantity > 0 and x.cost >= 0 for x in s.lots)


@settings(max_examples=200, deadline=None)
@given(valid_events())
def test_core_replay_reconciles(events: list[LedgerEvent]) -> None:
    s = LedgerState.replay(P, events)
    assert s.last_sequence == len(events)
    check_reconciliation(events, s)


@settings(max_examples=40, deadline=None)
@given(valid_events(), st.data())
def test_persisted_incremental_equals_replay_and_rebuild(
    events: list[LedgerEvent], data: st.DataObject
) -> None:
    with tempfile.TemporaryDirectory() as d:
        svc = make_service(Path(d))
        i = 0
        while i < len(events):  # record in random batches
            n = data.draw(st.integers(1, 7))
            svc.record(events[i : i + n])
            i += n
        incremental = svc.state(P)
        replayed = LedgerState.replay(P, svc.events(P))
        assert incremental.to_dict() == replayed.to_dict()
        assert svc.rebuild(P).to_dict() == replayed.to_dict()
        assert svc.state(P).to_dict() == replayed.to_dict()
        check_reconciliation(events, incremental)
