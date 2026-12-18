"""Digits-only instrument ids are shown unchanged in explanations (#219)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from foliosimlab.decisions.explain import (
    Fact,
    build_fact_sheet,
    explain,
    template_sentences,
    validate_text,
)
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.sim.config import SimConfig
from test_explain import MODEL, FakeProvider
from test_sim import NOW, World, bars, months, world

A, B, C = "840400", "000660", "716460"
KNOWN = {A, B, C}


def record(payload: dict[str, object]) -> DecisionRecord:
    return DecisionRecord("x", "p", date(2021, 6, 4), 0, "strategy", "hybrid@1", "decided",
                          payload=payload)  # fmt: skip


# Every place a strategy or crisis record names an instrument.
PAYLOAD: dict[str, object] = {
    "benchmark": A,
    "inputs": {
        "cash": "840400",
        "weights": {A: "0.5", B: "0.25"},
        "scores": {A: "0.750000"},
        "excluded": {B: "stale_data"},
        "held": [A, B],
    },
    "proposals": [{"instrument_id": B, "side": "buy", "amount": "1234.5"}],
    "alternatives": [{"action": "switch", "sell": A, "buy": C, "advantage": "0.1"}],
    "rationale": {
        "key": "strategy.hybrid.switch",
        "params": {"core": C, "instrument_id": A, "swaps": [{"sell": B, "buy": A}]},
    },
}


@pytest.mark.parametrize(
    ("lang", "cash", "amount", "weight"),
    [("de", "840.400", "1.234,5", "0,5"), ("en", "840,400", "1,234.5", "0.5")],
)
def test_digit_ids_stay_unchanged(lang: str, cash: str, amount: str, weight: str) -> None:
    d = record(PAYLOAD)
    sheet = build_fact_sheet(d, [], KNOWN, lang)
    by_id = {f.id: f for f in sheet}
    ids = {
        "payload.benchmark": A,
        "payload.inputs.held.0": A,
        "payload.inputs.held.1": B,
        "payload.proposals.0.instrument_id": B,
        "payload.alternatives.0.sell": A,
        "payload.alternatives.0.buy": C,
        "payload.rationale.params.core": C,
        "payload.rationale.params.instrument_id": A,
        "payload.rationale.params.swaps.0.sell": B,
        "payload.rationale.params.swaps.0.buy": A,
    }
    for fid, iid in ids.items():
        assert (by_id[fid].kind, by_id[fid].display) == ("instrument", iid), fid
    # Values filed under an id carry it, unchanged, in their label.
    weights, excluded = ("Gewicht", "Ausgeschlossen") if lang == "de" else ("Weight", "Excluded")
    assert by_id[f"payload.inputs.weights.{A}"].label == f"{weights} {A}"
    assert by_id[f"payload.inputs.weights.{B}"].label == f"{weights} {B}"
    assert by_id[f"payload.inputs.excluded.{B}"].label == f"{excluded} {B}"
    # Real numbers keep their formatting, even one equal to an id.
    assert by_id["payload.inputs.cash"].display == cash
    assert by_id["payload.proposals.0.amount"].display == amount
    assert by_id[f"payload.inputs.weights.{A}"].display == weight

    sentences = template_sentences(d, sheet, lang)
    for s in sentences:
        assert validate_text(s.text, [by_id[i] for i in s.facts], KNOWN, lang) == [], s.text
    body = " ".join(s.text for s in sentences)
    assert f"{A}: {weight}" in body and f"{B}: " in body and f"Instrument: {B}" in body
    assert "000.660" not in body and "716.460" not in body and "716,460" not in body


def fact(kind: str, value: str, instrument: str | None = None) -> Fact:
    return Fact("f", kind, value, "l", value, instrument)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_validator_with_digit_ids(lang: str) -> None:
    cited = [fact("instrument", A, A), fact("number", "5")]

    def codes(text: str, facts: list[Fact] = cited) -> set[str]:
        return {v["code"] for v in validate_text(text, facts, KNOWN, lang)}

    assert codes(f"5 x {A}.") == set()
    assert codes(f"{A}, 5.") == set()
    # Another instrument, or one that is not cited, is not allowed.
    assert "instrument_not_in_facts" in codes(f"5 x {B}.")
    assert "instrument_not_in_facts" in codes(f"5 x {A}.", [fact("number", "5")])
    # A reformatted id is not the id.
    assert "number_not_in_facts" in codes("840.400" if lang == "de" else "840,400")
    # Text around the id is still checked, including numbers that contain its digits.
    assert "number_not_in_facts" in codes(f"6 x {A}.")
    assert "number_not_in_facts" in codes(f"{A},5" if lang == "de" else f"{A}.5")


def test_cited_number_equal_to_an_id_is_a_number() -> None:
    assert validate_text("Cash 716460.", [fact("number", "716460")], KNOWN) == []


def simulated(tmp_path: Path) -> tuple[World, str]:
    w = world(tmp_path, (A,))
    bars(w, A, {d: "10.00" for d in months()})
    strategy = {"kind": "passive", "instrument": A}
    config = SimConfig((A,), date(2021, 1, 1), Decimal("1000"), Decimal("100"), 1,
                       strategy=strategy)  # fmt: skip
    w.sim.create("p", "Test", config, NOW)
    w.sim.advance("p")
    return w, "p"


@pytest.mark.parametrize("lang", ["de", "en"])
def test_simulated_decisions_and_llm_text(tmp_path: Path, lang: str) -> None:
    w, pid = simulated(tmp_path)
    events = w.ledger.events(pid)
    decisions = list_decisions(w.engine, pid)
    assert {d.kind for d in decisions} >= {"strategy", "proposal"}
    for d in decisions:
        out = explain(w.engine, d, 1, events, lang=lang)
        by_id = {f.id: f for f in out.facts}
        assert all(f.display == A for f in out.facts if f.kind == "instrument")
        for s in out.sentences:
            assert "840.400" not in s.text and "840,400" not in s.text
            bad = validate_text(s.text, [by_id[i] for i in s.facts], {A}, lang)
            # Internal refs ("passive@1", the decision id) are not numbers; the id must pass.
            assert [v for v in bad if v["text"] in (A, "840.400", "840,400")] == [], s.text
    d = next(x for x in decisions if x.kind == "proposal")
    good = [{"text": f"Buy {A}.", "facts": ["payload.fee", "payload.instrument_id"]}]
    out = explain(w.engine, d, 1, events, provider=FakeProvider(good), model=MODEL, lang=lang)
    assert (out.source, out.violations) == (f"llm:{MODEL}", [])
