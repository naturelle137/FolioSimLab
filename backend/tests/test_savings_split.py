"""Savings-plan conditions apply to the booked instalment only (#242); hand-computed fees."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from foliosimlab.core.events import Buy, Fee
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import SimConfig
from foliosimlab.strategy.base import Proposal, Side, StepContext, split_savings
from foliosimlab.strategy.crisis import rebalance_proposals
from foliosimlab.strategy.factory import make_strategy
from foliosimlab.tax.fees import EXAMPLE_PROFILES
from test_sim import NOW, World, bars, world

START, FEB, MAR = date(2024, 1, 2), date(2024, 2, 2), date(2024, 3, 4)
PASSIVE = {"version": 1, "kind": "passive", "instrument": "E"}


def run(tmp_path: Path, days: list[date], profile: str = "neobroker", capital: str = "50000",
        savings: str = "100", min_cash: D | None = None) -> World:  # fmt: skip
    w = world(tmp_path, ("E",))
    bars(w, "E", {d: "100.00" for d in days})
    cfg = SimConfig(("E",), START, D(capital), D(savings), 2, strategy=PASSIVE,
                    broker_profile=profile, min_cash_weight=min_cash)  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    return w


def orders(w: World, day: date) -> list[tuple[str, D, D]]:
    """``(execution, amount, fee)`` of the executed buys of ``day``."""
    return [(d.payload["execution"], D(d.payload["amount"]), D(d.payload["fee"]))
            for d in list_decisions(w.engine, "p", day)
            if d.kind == "proposal" and d.outcome == "executed"]  # fmt: skip


# Order fee: Neobroker 1.00; Direktbank 4.90 + 0.25 % of 50,000 = 129.90, capped at 59.90;
# Filialbank 1 % of 50,000 = 500.00. Plan fee on 100: free; 1.5 % = 1.50; 1.50 + 1 % = 2.50.
# On 200 (two instalments): free; 3.00; 3.50.
@pytest.mark.parametrize(
    ("profile", "order_fee", "plan_fee", "double_fee"),
    [("neobroker", "1.00", "0", "0"), ("direktbank", "59.90", "1.50", "3.00"),
     ("filialbank", "500.00", "2.50", "3.50")],
)  # fmt: skip
def test_golden_fees_of_the_example_profiles(
    tmp_path: Path, profile: str, order_fee: str, plan_fee: str, double_fee: str
) -> None:
    w = run(tmp_path / "a", [START, FEB], profile)
    assert orders(w, START) == [
        ("savings_plan", D("100"), D(plan_fee)),
        ("order", D("50000"), D(order_fee)),
    ]
    assert orders(w, FEB) == [("savings_plan", D("100"), D(plan_fee))]
    # Every fee stays with its own order (§ 20 Abs. 4 Satz 1 EStG: lot acquisition cost).
    events = w.ledger.events("p")
    buys = {e.decision_id for e in events if isinstance(e, Buy)}
    fees = [e for e in events if isinstance(e, Fee)]
    assert len({f.decision_id for f in fees}) == len(fees)
    assert {f.decision_id for f in fees} <= buys
    # February and March instalments are both booked on 03-04: one plan order over 200.
    w = run(tmp_path / "b", [START, MAR], profile)
    assert orders(w, MAR) == [("savings_plan", D("200"), D(double_fee))]


# Portfolio value 10,000, so the 1 % threshold is 100.
@pytest.mark.parametrize(
    ("cash", "savings", "expected"),
    [("199.99", "100", [("100", True)]),
     ("200.00", "100", [("100", True), ("100.00", False)]),
     ("99.99", "0", []),
     ("100.00", "0", [("100.00", False)]),
     ("100.00", "100", [("100", True)])],
)  # fmt: skip
def test_idle_cash_needs_the_threshold(
    cash: str, savings: str, expected: list[tuple[str, bool]]
) -> None:
    held = D("10000") - D(cash)
    c = StepContext(START, D(cash), D(savings), {"E": held / 100}, {"E": held}, {"E": D("100")})
    s = make_strategy(PASSIVE)
    s.observe(c)
    got = s.propose()
    assert [(p.amount, p.savings_plan) for p in got] == [(D(a), plan) for a, plan in expected]


def test_golden_fees_of_instalment_plus_idle_cash() -> None:
    # 100 instalment and 100 idle: plan 0 / 1.50 / 2.50; order 1.00 / max(5.15, 4.90) = 5.15 /
    # max(1.00, 9.90) = 9.90.
    for profile, plan, order in (("neobroker", "0", "1.00"), ("direktbank", "1.50", "5.15"),
                                 ("filialbank", "2.50", "9.90")):  # fmt: skip
        fees = EXAMPLE_PROFILES[profile]
        assert fees.fee(D("100"), savings_plan=True) == D(plan)
        assert fees.fee(D("100")) == D(order)


def test_split_is_proportional_and_respects_min_order() -> None:
    c = StepContext(START, D("1000"), D("100"), {}, {}, {})
    buys = [Proposal(i, Side.BUY, amount=D(a)) for i, a in
            (("A", "500"), ("B", "250"), ("C", "250"))]  # fmt: skip
    got = [(p.instrument_id, p.amount, p.savings_plan) for p in split_savings(buys, c)]
    assert got == [("A", D("50"), True), ("A", D("450"), False),
                   ("B", D("25"), True), ("B", D("225"), False),
                   ("C", D("25"), True), ("C", D("225"), False)]  # fmt: skip
    # Plan shares of 50 / 25 / 25 are below a minimum order of 30: B and C run as normal orders.
    got = [(p.instrument_id, p.amount, p.savings_plan) for p in split_savings(buys, c, D("30"))]
    assert got == [("A", D("50"), True), ("A", D("450"), False), ("B", D("250"), False),
                   ("C", D("250"), False)]  # fmt: skip


def test_core_satellite_hybrid_and_crisis_rebalance_split_too() -> None:
    c = StepContext(START, D("1000"), D("100"), {}, {}, {"A": D("10"), "B": D("10")})
    specs = [
        {"version": 1, "kind": "core_satellite", "core": "A", "core_weight": "0.5",
         "satellites": ["B"], "max_single_stock_weight": "0.5"},
        {"version": 1, "kind": "hybrid", "core": "A", "universe": ["B"], "holdings": 1},
    ]  # fmt: skip
    for spec in specs:
        s = make_strategy(spec)
        s.observe(c)
        buys = s.propose()
        assert sum(p.amount or 0 for p in buys if p.savings_plan) == D("100"), spec["kind"]
        assert sum(p.amount or 0 for p in buys if not p.savings_plan) == D("900"), spec["kind"]
    got = rebalance_proposals(c, {"A": D("0.5"), "B": D("0.5")}, D("0.05"))
    assert [(p.amount, p.savings_plan) for p in got] == [
        (D("50"), True), (D("450"), False), (D("50"), True), (D("450"), False)
    ]  # fmt: skip


def test_guardrails_hold_for_both_parts_together(tmp_path: Path) -> None:
    # Capital 400 + instalment 400, minimum cash 50 %: either part alone would leave 400 of 800.
    w = run(tmp_path, [START], capital="400", savings="400", min_cash=D("0.5"))
    got = [(d.payload["execution"], d.outcome, d.reason_key)
           for d in list_decisions(w.engine, "p") if d.kind == "proposal"]  # fmt: skip
    assert got == [("savings_plan", "executed", None),
                   ("order", "rejected", "guardrail_min_cash")]  # fmt: skip
    assert w.ledger.state("p").cash == {"EUR": D("400.00")}
    strategy = next(d for d in list_decisions(w.engine, "p") if d.kind == "strategy")
    assert [p["execution"] for p in strategy.payload["proposals"]] == ["savings_plan", "order"]
