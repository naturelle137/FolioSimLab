"""A booked Vorabpauschale stays as booked when prices are added or corrected later (#304).

Synthetic equity ETF, no Sparer-Pauschbetrag, start capital 10,000, order fee of the default
profile 1 EUR: 99.99 units bought on 2023-12-01 at 100.

2023 (Basiszins 2.55 %): 99.99 * 100 * 0.7 * 2.55 % = 178.48, gain to 101 = 99.99, bought in
December: 99.99 / 12 = 8.33.
2024 (Basiszins 2.29 %), first price of the year 2024-07-01 at 140: 99.99 * 140 * 0.7 * 2.29 %
= 224.40, below the gain to 150. After Teilfreistellung 157.08: KapESt 39.27, Soli 2.15 (the
issue reports 39.27 + 2.16 for the two years together).
"""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.core.events import TAX_BOOKINGS, Sell, TaxPaid, Vorabpauschale
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.sim.config import SimConfig, WithdrawalPlan
from foliosimlab.sim.counterfactual import Alternative, run_counterfactual
from foliosimlab.tax.engine import TaxEngine
from test_sim import NOW, World, bars, world

PRICES = {
    date(2023, 12, 1): "100",
    date(2023, 12, 29): "101",
    date(2024, 7, 1): "140",
    date(2024, 12, 31): "150",
    date(2025, 1, 2): "150",
}
LATE_JANUARY = {date(2024, 1, 2): "101"}


def fund(path: Path, prices: dict[date, str] | None = None, **config: Any) -> World:
    w = world(path, ())
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    bars(w, "F", prices or PRICES)
    cfg = SimConfig(
        ("F",), date(2023, 12, 1), D("10000"), D(0), 1,
        strategy={"kind": "target_weights", "weights": {"F": "1"}},
        freistellungsauftrag_share=D(0), **config,
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    return w


def shown(path: Path) -> tuple[str, list[tuple[str, int]]]:
    """Net liquidation value of the last day and the late-start-price notices."""
    got = TestClient(create_app(path)).get("/api/portfolios/p/performance").json()
    notices = [(n["instrument_id"], n["year"]) for n in got["tax_notices"]]
    return got["valuations"][-1]["net_liquidation_value"], notices


def records(w: World) -> list[Vorabpauschale]:
    return [e for e in w.ledger.events("p") if isinstance(e, Vorabpauschale)]


def as_up_to_v123(path: Path, monkeypatch: pytest.MonkeyPatch, **config: Any) -> World:
    """A portfolio booked without ``Vorabpauschale`` events."""
    calculate = TaxEngine._vorab_for_year
    with monkeypatch.context() as m:
        m.setattr(TaxEngine, "_vorab_for_year", lambda *a: ([], calculate(*a)[1]))
        w = fund(path, **config)
    assert not records(w)
    return w


def test_the_calculation_is_recorded_in_the_ledger(tmp_path: Path) -> None:
    w = fund(tmp_path)
    first, second = records(w)
    assert (first.year, first.instrument_id, first.amount.amount) == (2023, "F", D("8.33"))
    assert (first.start_price, first.end_price) == (D(100), D(101))
    assert (second.year, second.amount.amount) == (2024, D("224.40"))
    assert (second.start_price, second.end_price) == (D(140), D(150))
    assert second.start_price_day == date(2024, 7, 1)
    assert [a for _, a in second.lots] == [D("224.40")]
    journal = TestClient(create_app(tmp_path)).get("/api/portfolios/p/journal").json()
    entry = [e for e in journal if e["type"] == "Vorabpauschale"][-1]
    assert entry["payload"]["year"] == 2024
    assert entry["payload"]["amount"] == {"amount": "224.40", "currency": "EUR"}
    assert "lots" not in entry["payload"]


def test_ledger_events_alone_rebuild_the_booked_tax(tmp_path: Path) -> None:
    w = fund(tmp_path)
    events = w.ledger.events("p")
    engine = TaxEngine(
        "p", {"F": w.ledger.get_instrument("F")}, w.sim.config("p").tax_profile(), booked=events
    )  # no price source at all
    rebuilt = engine.run([e for e in events if not isinstance(e, TAX_BOOKINGS)])
    rebuilt += engine.start_day(date(2025, 1, 2))
    booked = [e for e in events if isinstance(e, TaxPaid)]
    assert [(e.kind, e.amount) for e in rebuilt if isinstance(e, TaxPaid)] == [
        (e.kind, e.amount) for e in booked
    ]
    assert sum(engine._taxed.values()) == D("232.73")
    assert not [f for f in engine.flags if f.code.startswith("vorabpauschale_not")]


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        LATE_JANUARY,  # added: an earlier first price of 2024
        {date(2023, 12, 1): "90"},  # corrected: start of 2023
        {date(2024, 7, 1): "120"},  # corrected: start of 2024
        {date(2024, 12, 31): "141"},  # corrected: end of 2024
    ],
)
def test_a_later_price_changes_nothing_that_was_booked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool, change: dict[date, str]
) -> None:
    w = as_up_to_v123(tmp_path, monkeypatch) if legacy else fund(tmp_path)
    events = w.ledger.events("p")
    before = shown(tmp_path)
    assert before == ("14117.81", [("F", 2023), ("F", 2024)])
    bars(w, "F", change)
    assert shown(tmp_path) == before
    w.sim.advance("p")  # no new day: nothing more is booked
    assert w.ledger.events("p") == events
    assert shown(tmp_path) == before


@pytest.mark.parametrize("legacy", [False, True])
def test_a_later_sale_deducts_what_was_booked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool
) -> None:
    plan = WithdrawalPlan(D(2000), 3, "2025-02")

    def run(name: str, change: dict[date, str]) -> World:
        path = tmp_path / name
        if legacy:
            w = as_up_to_v123(path, monkeypatch, withdrawal=plan)
        else:
            w = fund(path, withdrawal=plan)
        bars(w, "F", {**change, date(2025, 2, 3): "150"})
        w.sim.advance("p")
        return w

    control, changed = run("control", {}), run("changed", LATE_JANUARY)
    events = control.ledger.events("p")
    assert [e for e in events if isinstance(e, Sell)]
    assert changed.ledger.events("p") == events


def test_a_recorded_zero_stays_zero(tmp_path: Path) -> None:
    """One price in 2024: no gain, no Vorabpauschale. A January price added later would
    otherwise create one that was never taxed."""
    prices = {d: p for d, p in PRICES.items() if d != date(2024, 7, 1)}
    w = fund(tmp_path, prices)
    assert records(w)[-1].amount.amount == 0
    before = shown(tmp_path)
    assert ("F", 2024) in before[1]
    bars(w, "F", LATE_JANUARY)
    assert shown(tmp_path) == before


def test_counterfactual_replay_after_a_price_change(tmp_path: Path) -> None:
    w = fund(tmp_path)
    bars(w, "F", LATE_JANUARY)
    got = run_counterfactual(w.engine, w.store, "p", Alternative("replay"), date(2025, 1, 2))
    assert got["actual"]["final_value"] == got["counterfactual"]["final_value"]
    assert not got["diverging_decisions"]


def rising(base: str, step: str) -> dict[date, str]:
    """Weekdays of each month's first week and 28 December, up by ``step`` a month."""
    out: dict[date, str] = {}
    day = date(2023, 3, 1)
    while day <= date(2026, 3, 31):
        if (day.weekday() < 5 and day.day <= 7) or (day.month, day.day) == (12, 28):
            out[day] = str(D(base) + D(step) * ((day.year - 2023) * 12 + day.month))
        day += timedelta(1)
    return out


def shortfalls(path: Path, to: list[date]) -> World:
    """Two funds, savings and withdrawals, no Sparer-Pauschbetrag: the tax on the
    Vorabpauschale is not covered by cash, and the investor pays it in."""
    w = world(path, ())
    for iid, fund_type, prices in (
        ("F", FundType.EQUITY, rising("100", "1.5")),
        ("G", FundType.MIXED, rising("50", "0.4")),
    ):
        w.ledger.add_instrument(Instrument(iid, InstrumentType.ETF, "EUR", fund_type=fund_type))
        bars(w, iid, prices)
    cfg = SimConfig(
        ("F", "G"), date(2023, 3, 1), D("60000"), D("500"), 3,
        strategy={"kind": "target_weights", "weights": {"F": "0.6", "G": "0.4"}},
        freistellungsauftrag_share=D(0), withdrawal=WithdrawalPlan(D(3000), 5, "2024-06"),
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    for day in to:
        w.sim.advance("p", day)
    w.sim.advance("p")
    return w


def test_lot_ids_of_the_records_survive_a_tax_shortfall(tmp_path: Path) -> None:
    """A shortfall ``Deposit`` must not shift the lot ids of later records against a replay."""
    one = shortfalls(tmp_path / "one", [])
    months = [date(y, m, 28) for y in (2023, 2024, 2025, 2026) for m in range(1, 13)]
    stepped = shortfalls(
        tmp_path / "stepped", [d for d in months if date(2023, 3, 1) < d < date(2026, 3, 31)]
    )
    events = one.ledger.events("p")
    assert [e for e in events if (e.causation_id or "").startswith("tax_shortfall:")]
    assert {r.year for r in records(one)} == {2023, 2024, 2025}
    assert [e for e in events if isinstance(e, Sell) and e.event_time.year == 2026]
    assert stepped.ledger.events("p") == events

    engine = TaxEngine(
        "p",
        {i: one.ledger.get_instrument(i) for i in ("F", "G")},
        one.sim.config("p").tax_profile(),
        booked=events,
    )
    missing: list[tuple[int, str, int]] = []
    seen: set[int] = set()
    for e in events:
        if isinstance(e, Vorabpauschale):
            held = {x.lot_id for x in engine._state.lots}
            missing += [(e.year, e.instrument_id, i) for i, _ in e.lots if i not in held]
            seen.add(e.year)
        elif not isinstance(e, TAX_BOOKINGS):
            engine.process(e)
    assert seen == {2023, 2024, 2025}
    assert not missing

    values = [
        TestClient(create_app(tmp_path / name)).get("/api/portfolios/p/performance").json()
        for name in ("one", "stepped")
    ]
    assert values[0]["valuations"] == values[1]["valuations"]
    assert values[0]["valuations"][-1]["net_liquidation_value"] == "30524.09"
