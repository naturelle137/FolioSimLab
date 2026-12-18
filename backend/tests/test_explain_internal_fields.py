"""Explanations show no internal reference or raw field name (issue 222).

Simulated strategy portfolios with dividends, crisis rules and a withdrawal plan; every
template sentence of every recorded decision is checked in German and English.
"""

import re
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.decisions import explain
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.sim.config import DividendMode, SimConfig, WithdrawalMode, WithdrawalPlan
from foliosimlab.strategy.factory import parse_strategy_yaml
from test_sim import NOW, World, action, world
from test_strategies import market

CRISIS = (
    "crisis:\n  benchmark: E\n  act: {act}\n"
    "  portfolio_drawdown: {{observe: 0.01, review: 0.02, act: 0.03}}\n"
    "  benchmark_drawdown: {{observe: 0.01, review: 0.02, act: 0.03}}\n"
)
STRATEGIES = {
    "passive": "version: 1\nkind: passive\ninstrument: E\n" + CRISIS.format(act="pause_buys"),
    "core_satellite": "version: 1\nkind: core_satellite\ncore: E\ncore_weight: 0.5\n"
    "satellites: [A, B]\nrebalancing: band\nband: 0.01\n" + CRISIS.format(act="rebalance"),
    "hybrid": "version: 1\nkind: hybrid\ncore: E\nuniverse: [A, B, C]\nholdings: 2\n"
    "min_advantage: 0.2\n",
}
# Field names with underscores, id-like references and versions, raw enum values.
INTERNAL = re.compile(
    r"[a-z]_[a-z]|@\d|:\d{4}-\d{2}|strategy (decision|version)|withdrawal:|E-\d"
    r"|(^|; |: )(mode|key|rationale|payout|reinvest|base|year|tax|fees|paid):"
)


def simulate(tmp_path: Path, kind: str) -> tuple[World, list[DecisionRecord]]:
    w = world(tmp_path, ("A", "B", "C"))
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    market(w)
    for iid in ("E", "A", "B", "C"):
        action(w, iid, date(2020, 6, 1), CorporateActionKind.DIVIDEND, "1.00")
    cfg = SimConfig(
        ("E", "A", "B", "C"), date(2020, 1, 1), D("5000"), D("0"), 1,
        strategy=parse_strategy_yaml(STRATEGIES[kind]),
        dividend_mode=DividendMode.SPLIT, reinvest_share=D("0.5"),
        withdrawal=WithdrawalPlan(
            D(0), 1, "2021-01", "2021-06", mode=WithdrawalMode.PERCENT, rate=D("12")
        ),
    )  # fmt: skip
    w.sim.create("p", kind, cfg, NOW)
    w.sim.advance("p")
    return w, list_decisions(w.engine, "p")


def check(records: list[DecisionRecord], events: list[Any], lang: str) -> None:
    known = {"E", "A", "B", "C"}
    for d in records:
        sheet = explain.build_fact_sheet(d, events, known, lang)
        by_id = {f.id: f for f in sheet}
        for f in sheet:  # cited facts are listed in the UI with label and value
            assert not INTERNAL.search(f"{f.label}: {f.display}"), (d.kind, f)
            field = explain._field(f.id)
            if f.id.startswith("payload.") and field != "key" and field not in known:
                assert field in explain._tbl("LABELS", lang), (d.kind, f.id)
        for s in explain.template_sentences(d, sheet, lang):
            assert not INTERNAL.search(s.text), s.text
            cited = [by_id[i] for i in s.facts]
            assert explain.validate_text(s.text, cited, known, lang) == [], s.text


@pytest.mark.parametrize("kind", STRATEGIES)
def test_no_internal_fields_and_every_sentence_validates(tmp_path: Path, kind: str) -> None:
    w, records = simulate(tmp_path, kind)
    kinds = {d.kind for d in records}
    assert {"strategy", "proposal", "dividend", "dividend_reinvest", "withdrawal"} <= kinds
    assert {"withdrawal_base", "withdrawal_sale"} <= kinds
    assert ("crisis" in kinds) == (kind != "hybrid")
    # The records keep the references; only the explanation leaves them out.
    assert any("strategy_decision" in d.payload for d in records)
    for lang in ("de", "en"):
        check(records, w.ledger.events("p"), lang)


@pytest.mark.parametrize(
    ("lang", "strategy", "sentence"),
    [
        ("de", "Kern und Satelliten",
         "Vorschläge der Strategie: Instrument: E; Begründung: Positionen halten; Seite: Halten."),
        ("en", "Core and satellites",
         "Strategy proposals: Instrument: E; Rationale: Hold positions; Side: Hold."),
    ],
)  # fmt: skip
def test_values_are_translated(lang: str, strategy: str, sentence: str) -> None:
    proposal = {"instrument_id": "E", "side": "hold", "rationale": "strategy.core_satellite.hold"}
    d = DecisionRecord(
        "p:2021-01-04:1", "p", date(2021, 1, 4), 1, "strategy", "core_satellite@1", "hold",
        None, {"strategy_version": "core_satellite@1", "proposals": [proposal]}, 1,
    )  # fmt: skip
    sheet = explain.build_fact_sheet(d, [], {"E"}, lang)
    assert sentence in [s.text for s in explain.template_sentences(d, sheet, lang)]
    assert {f.id: f.display for f in sheet}["decision.strategy"] == strategy


def test_exponent_notation_is_shown_as_a_number() -> None:
    d = DecisionRecord(
        "p:2024-02-05:1", "p", date(2024, 2, 5), 1, "delisting", "passive@1", "executed",
        None, {"instrument_id": "E", "value": "0E-8"}, 1,
    )  # fmt: skip
    sheet = explain.build_fact_sheet(d, [], {"E"})
    assert {f.id: f.display for f in sheet}["payload.value"] == "0,00"
