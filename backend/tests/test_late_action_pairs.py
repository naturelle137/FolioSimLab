"""#241: every pair of corporate actions, one of them late, against the on-time run.

A late run must end with the units of the on-time run, or reject an action visibly and end
with the units of the on-time run without it. Synthetic data, flat prices.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from itertools import product
from pathlib import Path

import pytest

from foliosimlab.core.events import DividendPaid, parse_ref
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.ports import CorporateAction, CorporateActionKind
from foliosimlab.decisions.explain import build_fact_sheet
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.sim.config import DividendMode, SimConfig
from foliosimlab.sim.counterfactual import Alternative, fork
from test_sim import NOW, World, bars, world

SPLIT, SPIN = CorporateActionKind.SPLIT, CorporateActionKind.SPIN_OFF
MERGER, CASH = CorporateActionKind.STOCK_MERGER, CorporateActionKind.CASH_MERGER
DELIST, DIV = CorporateActionKind.DELISTING, CorporateActionKind.DIVIDEND
KINDS = (SPLIT, SPIN, MERGER, CASH, DELIST)
HAND_OUTS = (SPIN, MERGER)

DAYS = [date(2024, 1, d) for d in (2, 8, 10, 15, 19, 22, 23, 24)]
EARLY, LATER = date(2024, 1, 10), date(2024, 1, 15)
ARRIVAL = date(2024, 1, 19)  # the last day simulated without the late action


def make(iid: str, ex: date, kind: CorporateActionKind, into: str | None = None) -> CorporateAction:
    value = {SPLIT: D(10), SPIN: D(1), MERGER: D(2), CASH: D(10), DELIST: D(10), DIV: D(1)}[kind]
    return CorporateAction(
        iid, ex, kind, value, "csv", f"{iid}:{ex}", into if kind in HAND_OUTS else None,
        D("0.25") if kind is SPIN else None, D(0) if kind is MERGER else None,
        D(10) if kind is MERGER else None,
    )  # fmt: skip


def portfolio(path: Path) -> World:
    """About equal parts of S, T and K, bought once: C and D are only ever received, and the
    proceeds of a closed position stay cash (the strategy decides on the month's first day)."""
    w = world(path, ("S", "T", "K"))
    for iid in ("C", "D"):
        w.ledger.add_instrument(Instrument(iid, InstrumentType.STOCK, "EUR"))
    for iid in ("S", "T", "K", "C", "D"):
        bars(w, iid, {d: "100" if d == DAYS[0] else "10" for d in DAYS})
    cfg = SimConfig(
        ("S", "T", "K"), DAYS[0], D("3000"), dividend_mode=DividendMode.PAYOUT,
        strategy={"kind": "core_satellite", "core": "K", "satellites": ["S", "T"],
                  "core_weight": "0.34", "deploy_threshold": "1"},
    )  # fmt: skip
    w.sim.create("p", "p", cfg, NOW)
    return w


def run(path: Path, known: list[CorporateAction], late: list[CorporateAction]) -> World:
    """``known`` actions are stored from the start, ``late`` ones after their ex-dates."""
    w = portfolio(path)
    if known:
        w.store.write_actions(known, NOW)
    w.sim.advance("p", ARRIVAL)
    if late:
        w.store.write_actions(late, NOW)
    w.sim.advance("p")
    return w


def units(w: World) -> dict[str, D]:
    return {i: q for i, q in w.ledger.state("p").positions().items() if q}


def rejected(w: World, a: CorporateAction) -> list[DecisionRecord]:
    out = []
    for d in list_decisions(w.engine, "p"):
        ref = parse_ref(d.payload.get("data_ref"))
        if d.outcome == "rejected" and ref == (a.instrument_id, a.ex_date, a.kind.value):
            out.append(d)
    return out


@dataclass(frozen=True)
class Pair:
    relation: str
    first: CorporateActionKind  # the action that arrives late
    second: CorporateActionKind
    timing: str

    def actions(self) -> tuple[CorporateAction, CorporateAction]:
        ex1, ex2 = (LATER, EARLY) if self.timing == "after_booked" else (EARLY, LATER)
        match self.relation:
            case "same_share":
                return make("S", ex1, self.first, "C"), make("S", ex2, self.second, "D")
            case "late_into_held":
                return make("T", ex1, self.first, "S"), make("S", ex2, self.second, "D")
            case "late_into_new":  # the receiving share is not held before the hand-out
                return make("T", ex1, self.first, "C"), make("C", ex2, self.second, "D")
            case _:  # "other_into_late"
                return make("S", ex1, self.first, "C"), make("T", ex2, self.second, "S")

    def __str__(self) -> str:
        return f"{self.relation}-{self.first.value}-{self.second.value}-{self.timing}"


def pairs() -> Iterator[Pair]:
    relations = {
        "same_share": (KINDS, KINDS),
        "late_into_held": (HAND_OUTS, KINDS),
        "late_into_new": (HAND_OUTS, KINDS),
        "other_into_late": (KINDS, HAND_OUTS),
    }
    for relation, (first, second) in relations.items():
        for a, b, timing in product(first, second, ("before_booked", "both_late", "after_booked")):
            yield Pair(relation, a, b, timing)


@pytest.mark.parametrize("pair", pairs(), ids=str)
def test_late_pair_matches_the_on_time_run_or_is_rejected(tmp_path: Path, pair: Pair) -> None:
    first, second = pair.actions()
    both = pair.timing == "both_late"
    late = run(tmp_path / "late", [] if both else [second], [first, *([second] if both else [])])
    got = units(late)
    if got == units(run(tmp_path / "on_time", [first, second], [])):
        return
    refused = [a for a in (first, second) if rejected(late, a)]
    assert refused, f"{got} differs from the on-time run without a rejected action"
    accepted = [a for a in (first, second) if a not in refused]
    assert got == units(run(tmp_path / "without", accepted, []))


# -- the review finding: a hand-out into a share that has changed since -----------------


@pytest.mark.parametrize("into", ["S", "C"])  # held before the hand-out, or never held
@pytest.mark.parametrize("kind", HAND_OUTS)
def test_late_hand_out_into_a_split_share_is_rejected(
    tmp_path: Path, kind: CorporateActionKind, into: str
) -> None:
    split, hand_out = make(into, LATER, SPLIT), make("T", EARLY, kind, into)
    w = run(tmp_path, [split], [hand_out])
    (record,) = rejected(w, hand_out)
    assert record.reason_key == "late_action_received_share_changed"
    assert units(w) == units(run(tmp_path / "without", [split], []))
    for lang, words in (("de", "erhaltene"), ("en", "received")):
        assert words in str(build_fact_sheet(record, [], {"S", "T"}, lang))
    branch = fork(w.engine, w.store, "p", DAYS[0], Alternative("replay"))
    branch.sim.advance("p", branch.end)
    assert branch.ledger.events("p") == w.ledger.events("p")


def test_late_hand_out_flags_dividends_of_the_received_share(tmp_path: Path) -> None:
    merger = make("T", EARLY, MERGER, "S")
    w = run(tmp_path, [make("S", LATER, DIV)], [merger])
    (record,) = [d for d in list_decisions(w.engine, "p") if d.kind == "stock_merger"]
    assert record.outcome == "executed"
    assert record.payload["received_share_dividends"] == "2024-01-15"
    events = [e for e in w.ledger.events("p") if e.decision_id == record.id]
    for lang, words in (("de", "erhaltenen Anteils"), ("en", "received share")):
        assert words in str(build_fact_sheet(record, events, {"S", "T"}, lang))


def test_late_hand_out_and_dividend_of_the_received_share_together(tmp_path: Path) -> None:
    merger, dividend = make("T", EARLY, MERGER, "S"), make("S", LATER, DIV)
    w = run(tmp_path, [], [merger, dividend])
    (paid,) = [e for e in w.ledger.events("p") if isinstance(e, DividendPaid)]
    (record,) = [d for d in list_decisions(w.engine, "p") if d.kind == "stock_merger"]
    # Either the dividend includes the merged shares or the merger says that it does not.
    full = paid.gross.amount > D("25")
    assert full != ("received_share_dividends" in record.payload)


def test_replay_of_a_hand_out_booked_before_a_same_day_split(tmp_path: Path) -> None:
    """Both arrive after the last day, in separate runs: the split is not yet known to the first."""
    w = portfolio(tmp_path)
    w.sim.advance("p", DAYS[4])
    for late_action in (make("T", EARLY, MERGER, "S"), make("S", LATER, SPLIT)):
        w.store.write_actions([late_action], NOW)
        w.sim.advance("p", DAYS[4])
    (record,) = [d for d in list_decisions(w.engine, "p") if d.kind == "stock_merger"]
    assert record.outcome == "executed"
    branch = fork(w.engine, w.store, "p", DAYS[0], Alternative("replay"))
    branch.sim.advance("p", branch.end)
    assert branch.ledger.events("p") == w.ledger.events("p")
    assert list_decisions(branch.engine, "p") == list_decisions(w.engine, "p")


def test_replay_of_a_hand_out_booked_before_the_split_was_known(tmp_path: Path) -> None:
    """The split of the received share arrives after the late merger was booked."""
    w = portfolio(tmp_path)
    w.sim.advance("p", DAYS[4])
    w.store.write_actions([make("T", EARLY, MERGER, "S")], NOW)
    w.sim.advance("p", DAYS[5])
    w.store.write_actions([make("S", LATER, SPLIT)], NOW)
    w.sim.advance("p")
    on_time = run(
        tmp_path / "on_time", [make("T", EARLY, MERGER, "S"), make("S", LATER, SPLIT)], []
    )
    assert units(w) == units(on_time)
    branch = fork(w.engine, w.store, "p", DAYS[0], Alternative("replay"))
    branch.sim.advance("p", branch.end)
    assert branch.ledger.events("p") == w.ledger.events("p")
