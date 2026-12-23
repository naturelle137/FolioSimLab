"""A withdrawal plan never stops a portfolio for good (#292): missing prices, sales below the fee.

Neobroker profile: flat fee 1.00 per order. Positions are taken over at their price
(``avg_cost`` = close), so a sale loses the fee (§ 20 Abs. 4 Satz 1 EStG) and owes no tax.
"""

import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from foliosimlab.core.events import Sell, Withdrawal
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import (
    OpeningPosition,
    SavingsPlan,
    SimConfig,
    WithdrawalMode,
    WithdrawalPlan,
)
from foliosimlab.sim.counterfactual import Alternative, fork
from test_sim import NOW, World, action, bars, world

START = date(2024, 1, 2)
MONTHS = [START, date(2024, 2, 1), date(2024, 3, 1), date(2024, 4, 2), date(2024, 5, 2)]


def weekdays(first: date, last: date) -> list[date]:
    days = (first + timedelta(days=i) for i in range((last - first).days + 1))
    return [d for d in days if d.weekday() < 5]


def snapshots(w: World) -> list[Any]:
    with w.engine.connect() as c:
        return [tuple(r) for r in c.execute(text("SELECT * FROM valuation_snapshot ORDER BY day"))]


def amounts_compared(v: Any) -> Any:
    """A run reads cash as ``200`` before it is stored and ``200.00`` afterwards: compare values."""
    if isinstance(v, dict):
        return {k: amounts_compared(x) for k, x in v.items()}
    if isinstance(v, list):
        return [amounts_compared(x) for x in v]
    if isinstance(v, str) and v.replace(".", "", 1).isdigit():
        return D(v)
    return v


def outcome(w: World) -> tuple[Any, ...]:
    decisions = [
        replace(d, payload=amounts_compared(d.payload)) for d in list_decisions(w.engine, "p")
    ]
    return w.ledger.events("p"), decisions, snapshots(w)


def assert_replays(w: World, day: date) -> None:
    b = fork(w.engine, w.store, "p", day, Alternative("replay"))
    b.sim.advance("p", b.end)
    assert b.ledger.events("p") == w.ledger.events("p")
    assert list_decisions(b.engine, "p") == list_decisions(w.engine, "p")
    b.engine.dispose()


def records(w: World, kind: str) -> list[Any]:
    return [d for d in list_decisions(w.engine, "p") if d.kind == kind]


def sold(w: World) -> list[tuple[str, D]]:
    return [(e.instrument_id, e.quantity) for e in w.ledger.events("p") if isinstance(e, Sell)]


def paid(w: World) -> list[D]:
    return [e.amount.amount for e in w.ledger.events("p") if isinstance(e, Withdrawal)]


def depot(
    path: Path,
    positions: dict[str, tuple[str, str]],  # id -> quantity, price
    plan: WithdrawalPlan,
    days: list[date] = MONTHS,
    **kw: Any,
) -> World:
    path.mkdir(exist_ok=True)
    w = world(path, tuple(sorted(positions)))
    for iid, (_, price) in positions.items():
        bars(w, iid, {d: price for d in days})
    cfg = SimConfig(
        tuple(sorted(positions)),
        START,
        kw.pop("start_capital", D(0)),
        opening_positions=tuple(
            OpeningPosition(i, D(q), D(p)) for i, (q, p) in sorted(positions.items())
        ),
        withdrawal=plan,
        **kw,
    )
    w.sim.create("p", "t", cfg, NOW, kind="simulation")
    w.sim.advance("p")
    assert w.ledger.rebuild("p").to_dict() == w.ledger.state("p").to_dict()
    return w


# -- A: a missing price on the day the yearly base is taken --------------------------------------
def test_percent_plan_continues_after_a_missing_base_price(tmp_path: Path) -> None:
    days = weekdays(START, date(2024, 3, 8))
    gap = (date(2024, 1, 25), date(2024, 2, 8))

    def make(path: Path) -> World:
        path.mkdir()
        w = world(path, ("S", "T"))
        bars(w, "S", {d: "10.00" for d in days if not gap[0] <= d <= gap[1]})
        bars(w, "T", {d: "10.00" for d in days})
        cfg = SimConfig(
            ("S", "T"), START, D("10000"),
            strategy={"kind": "target_weights", "weights": {"S": "1"}},
            withdrawal=WithdrawalPlan(D(0), 1, "2024-02", None, WithdrawalMode.PERCENT, D("4")),
        )  # fmt: skip
        w.sim.create("p", "t", cfg, NOW, kind="simulation")
        return w

    daily, once = make(tmp_path / "daily"), make(tmp_path / "once")
    for d in days:
        daily.sim.advance("p", d)
    daily.sim.advance("p")
    once.sim.advance("p")
    assert outcome(daily) == outcome(once)
    bases = records(once, "withdrawal_base")
    assert [d.outcome for d in bases] == ["rejected"] * 6 + ["executed"]  # 02-01..02-08, 02-09
    assert bases[-1].day == date(2024, 2, 9)
    keys = [e.causation_id for e in once.ledger.events("p") if isinstance(e, Withdrawal)]
    assert keys == ["withdrawal:2024-02", "withdrawal:2024-03"]
    assert_replays(daily, date(2024, 2, 5))


# -- B: a sale worth less than its fee -------------------------------------------------------------
@pytest.mark.parametrize("small,large", [("A", "B"), ("B", "A")])
def test_a_part_below_its_fee_is_left_out(tmp_path: Path, small: str, large: str) -> None:
    # 50.00 pro rata would take about 0.50 from the single share: less than the 1.00 fee.
    # The large position pays alone: 0.51 sh * 100.00 = 51.00, fee 1.00 -> 50.00.
    w = depot(
        tmp_path / "w",
        {small: ("1", "100.00"), large: ("100", "100.00")},
        WithdrawalPlan(D("50"), 1, "2024-02"),
    )
    assert paid(w) == [D("50.00")] * 4
    assert sold(w) == [(large, D("0.51"))] * 4
    assert w.ledger.state("p").positions() == {small: D("1"), large: D("97.96")}
    assert w.ledger.state("p").cash == {"EUR": D("0.00")}
    first = records(w, "withdrawal")[0]
    assert (first.reason_key, first.payload["left_out"], first.payload["fees"]) == (
        "withdrawal_sold_to_fund", [small], "1.00")  # fmt: skip
    assert_replays(w, date(2024, 3, 1))


@pytest.mark.parametrize(
    "plan,amounts",
    [
        # base 101 * 100.00 = 10100.00; 6 % / 12 = 50.50 (2024)
        # 2025: 9997.00 left, 49.985 -> 49.98 (half-even)
        (WithdrawalPlan(D(0), 1, "2024-11", None, WithdrawalMode.PERCENT, D("6")),
         ["50.50", "50.50", "49.98"]),
        (WithdrawalPlan(D("50"), 1, "2024-11", None, WithdrawalMode.INDEXED, None, D("10")),
         ["50.00", "50.00", "55.00"]),
    ],
)  # fmt: skip
def test_percent_and_indexed_modes_leave_the_part_out(
    tmp_path: Path, plan: WithdrawalPlan, amounts: list[str]
) -> None:
    days = [START, date(2024, 11, 1), date(2024, 12, 2), date(2025, 1, 2)]
    w = depot(tmp_path / "w", {"A": ("1", "100.00"), "B": ("100", "100.00")}, plan, days)
    assert paid(w) == [D(a) for a in amounts]
    assert {i for i, _ in sold(w)} == {"B"}
    assert w.ledger.state("p").positions()["A"] == D("1")


def test_single_position_sells_more_than_a_tiny_withdrawal_to_cover_its_fee(
    tmp_path: Path,
) -> None:
    # 0.50 needs a sale above the 1.00 fee: 1.51 (0.0151 sh), 0.51 net, 0.01 stays in cash.
    plan = WithdrawalPlan(D("0.50"), 1, "2024-02", "2024-02")
    w = depot(tmp_path / "w", {"A": ("100", "100.00")}, plan)
    assert paid(w) == [D("0.50")] and sold(w) == [("A", D("0.0151"))]
    assert w.ledger.state("p").cash == {"EUR": D("0.01")}


def test_positions_that_each_cover_little_more_than_the_fee_are_all_sold(tmp_path: Path) -> None:
    # Each nets 0.50; together they cover 0.90, neither does alone.
    plan = WithdrawalPlan(D("0.90"), 1, "2024-02", "2024-02")
    w = depot(tmp_path / "w", {"A": ("1", "1.50"), "B": ("1", "1.50")}, plan)
    assert paid(w) == [D("0.90")]
    assert sorted(sold(w)) == [("A", D("1")), ("B", D("1"))]


@pytest.mark.parametrize("small,large", [("A", "B"), ("B", "A")])
def test_shortfall_keeps_the_position_worth_less_than_its_fee(
    tmp_path: Path, small: str, large: str
) -> None:
    # The large share brings 100.00 - 1.00; the other one is worth 0.60 < 1.00 and stays.
    w = depot(
        tmp_path / "w",
        {small: ("1", "0.60"), large: ("1", "100.00")},
        WithdrawalPlan(D("200"), 1, "2024-02"),
    )
    assert paid(w) == [D("99.00")] and sold(w) == [(large, D("1"))]
    assert w.ledger.state("p").positions() == {small: D("1")}
    rec = records(w, "withdrawal")
    assert [(d.outcome, d.reason_key, d.payload["left_out"]) for d in rec] == [
        ("shortfall", "withdrawal_shortfall", [small])
    ]
    assert w.sim.withdrawal_shortfall("p")
    assert_replays(w, date(2024, 3, 1))


def test_shortfall_without_any_sellable_position(tmp_path: Path) -> None:
    w = depot(tmp_path / "w", {"A": ("1", "0.60")}, WithdrawalPlan(D("50"), 1, "2024-02"))
    assert paid(w) == [] and sold(w) == []
    assert [(d.outcome, d.payload["paid"]) for d in records(w, "withdrawal")] == [
        ("shortfall", "0")
    ]


def test_tax_withheld_before_the_fee_leaves_the_sale_out(tmp_path: Path) -> None:
    # Cost 0, no allowance: of the 1.20 share, 0.31 tax is withheld before the 1.00 fee is
    # charged, and there is no cash for the rest of it.
    path = tmp_path / "w"
    path.mkdir()
    w = world(path, ("A",))
    bars(w, "A", {d: "1.20" for d in MONTHS})
    cfg = SimConfig(
        ("A",), START, D(0), freistellungsauftrag_share=D(0),
        opening_positions=(OpeningPosition("A", D(1), D(0)),),
        withdrawal=WithdrawalPlan(D("5"), 1, "2024-02"),
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW, kind="simulation")
    w.sim.advance("p")
    assert sold(w) == [] and w.sim.withdrawal_shortfall("p")


def test_savings_plan_and_withdrawal_on_the_same_day(tmp_path: Path) -> None:
    # The instalment stays reserved for its order; the large position pays the withdrawal.
    w = depot(
        tmp_path / "w",
        {"A": ("1", "100.00"), "B": ("100", "100.00")},
        WithdrawalPlan(D("50"), 1, "2024-02", "2024-02"),
        savings_plans=(SavingsPlan("1", "B", D("25"), 1, "2024-02", "2024-02"),),
    )
    assert paid(w) == [D("50.00")] and sold(w) == [("B", D("0.51"))]
    assert [d.outcome for d in records(w, "savings_plan")] == ["executed"]
    assert w.ledger.state("p").positions() == {"A": D(1), "B": D("99.74")}


def test_days_simulated_before_the_fix_keep_their_sales(tmp_path: Path) -> None:
    # With 10.00 cash, 1.2.2 sold the part below its fee and paid the fee from cash.
    path = tmp_path / "w"
    path.mkdir()
    w = world(path, ("A", "B"))
    for iid in ("A", "B"):
        bars(w, iid, {d: "100.00" for d in MONTHS})
    cfg = SimConfig(
        ("A", "B"), START, D("10"),
        opening_positions=(
            OpeningPosition("A", D(1), D(100)),
            OpeningPosition("B", D(100), D(100)),
        ),
        withdrawal=WithdrawalPlan(D("50"), 1, "2024-02"),
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW, kind="simulation")
    w.sim.store_sale_rules_from("p", date.max)  # what the earlier version does
    w.sim.advance("p", date(2024, 2, 1))
    assert [i for i, _ in sold(w)] == ["A", "B"]
    with w.engine.begin() as c:
        c.execute(text("UPDATE sim_portfolio SET config=json_remove(config, '$.sale_rules_from')"))
    w.sim.advance("p")
    assert w.sim.sale_rules_from("p") == date(2024, 2, 2)
    assert [i for i, _ in sold(w)] == ["A", "B", "B", "B", "B"]
    assert_replays(w, START)
    assert_replays(w, date(2024, 3, 1))


def test_a_withdrawal_of_nothing_is_recorded_once(tmp_path: Path) -> None:
    def make(path: Path) -> World:
        path.mkdir()
        w = world(path)
        bars(w, "S", {d: "10.00" for d in MONTHS})
        plan = WithdrawalPlan(D(0), 1, "2024-02", None, WithdrawalMode.PERCENT, D("4"))
        w.sim.create(
            "p", "t", SimConfig(("S",), START, D(0), withdrawal=plan), NOW, kind="simulation"
        )
        return w

    daily, once = make(tmp_path / "daily"), make(tmp_path / "once")
    for d in MONTHS:
        daily.sim.advance("p", d)
    once.sim.advance("p")
    assert outcome(daily) == outcome(once)


# -- randomised: day by day equals one run --------------------------------------------------------
IDS = ("A", "B", "E")


def random_case(seed: int) -> tuple[SimConfig, dict[str, dict[date, str]], list[Any], list[date]]:
    rng = random.Random(seed)
    days = weekdays(date(2023, 11, 1), date(2024, 2, 16))
    prices: dict[str, dict[date, str]] = {}
    for iid in IDS:
        level = rng.choice([D("0.70"), D("3"), D("40"), D("100")])
        gap = rng.randrange(5, len(days) - 15)
        missing = set(days[gap : gap + rng.choice([0, 3, 12])])
        prices[iid] = {}
        for d in days:
            # The Vorabpauschale of the fund needs its year-end prices.
            year_end = date(2023, 12, 20) <= d <= date(2024, 1, 8)
            level = max(D("0.05"), level * D(rng.randrange(960, 1045)) / 1000).quantize(D("0.0001"))
            if d not in missing or year_end:
                prices[iid][d] = str(level)
    actions = [
        (iid, rng.choice(days[5:]), kind, value)
        for iid in IDS
        for kind, value in (
            (CorporateActionKind.SPLIT, rng.choice(["2", "0.5", "3"])),
            (CorporateActionKind.DIVIDEND, rng.choice(["0.01", "0.40", "2.00"])),
        )
        if rng.random() < 0.6
    ]
    opening = tuple(
        OpeningPosition(
            i,
            D(rng.choice(["0.01", "0.2", "1", "3", "50"])),
            D(rng.choice(["0", "1", "40", "200"])),
        )
        for i in IDS
        if rng.random() < 0.8
    )
    plans = tuple(
        SavingsPlan(str(n), rng.choice(IDS), D(rng.choice(["1", "5", "25", "100"])),
                    rng.randrange(1, 29), "2023-11")
        for n in range(rng.choice([0, 0, 1, 2]))
    )  # fmt: skip
    mode = rng.choice(list(WithdrawalMode))
    amount = D(rng.choice(["0.30", "2", "30", "80", "500"]))
    plan = WithdrawalPlan(
        D(0) if mode is WithdrawalMode.PERCENT else amount,
        rng.randrange(1, 29),
        rng.choice(["2023-11", "2023-12", "2024-02"]),
        None,
        mode,
        D(rng.choice(["1", "12", "60"])) if mode is WithdrawalMode.PERCENT else None,
        D("5") if mode is WithdrawalMode.INDEXED else None,
    )
    cfg = SimConfig(
        IDS,
        days[0],
        D(rng.choice(["0", "0", "3", "200"])),
        savings_plans=plans or None,
        freistellungsauftrag_share=D(rng.choice(["0", "1"])),
        opening_positions=opening,
        withdrawal=plan,
        broker_profile=rng.choice(["neobroker", "neobroker", "direktbank"]),
    )
    # Every seventh seed walks every single day; the others stop at random days.
    stops = days if seed % 7 == 0 else sorted(rng.sample(days, rng.choice([4, 10, 20])))
    return cfg, prices, actions, stops


def random_world(
    path: Path, cfg: SimConfig, prices: dict[str, dict[date, str]], actions: list[Any]
) -> World:
    path.mkdir()
    w = world(path, ("A", "B"))
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    for iid, series in prices.items():
        bars(w, iid, series)
    for a in actions:
        action(w, *a)
    w.sim.create("p", "t", cfg, NOW, kind="simulation")
    return w


def test_random_runs_in_steps_equal_one_run(tmp_path: Path) -> None:
    left_out = shortfalls = rejected_bases = 0
    for seed in range(14):
        cfg, prices, actions, stops = random_case(seed)

        once, steps = (
            random_world(tmp_path / f"{seed}-{name}", cfg, prices, actions)
            for name in ("once", "steps")
        )
        once.sim.advance("p")
        for d in stops:
            steps.sim.advance("p", d)
        steps.sim.advance("p")
        assert outcome(steps) == outcome(once), f"seed {seed}"
        assert all(row[2] >= 0 for row in snapshots(once)), f"negative cash, seed {seed}"
        once.ledger.rebuild("p")  # replays every event: the ledger rejects negative cash
        for rec in list_decisions(once.engine, "p"):
            left_out += bool(rec.payload.get("left_out"))
            shortfalls += rec.outcome == "shortfall"
            rejected_bases += rec.kind == "withdrawal_base" and rec.outcome == "rejected"
        once.engine.dispose()
        steps.engine.dispose()
    # The cases of #292 do occur in these runs.
    assert left_out and shortfalls and rejected_bases
