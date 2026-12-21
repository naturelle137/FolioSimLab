"""Decision explanations: fact sheet, template, validator, fallback, cache, API (fake LLM only)."""

import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.server import create_app
from foliosimlab.decisions.explain import (
    PROMPT_VERSION,
    build_fact_sheet,
    explain,
    template_sentences,
    validate_sentences,
    validate_text,
)
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.llm.port import LlmError, LlmResult
from test_sim import World, three_years

MODEL = "qwen3:4b"


class FakeProvider:
    """In-process stand-in for a local model; never touches the network."""

    def __init__(self, sentences: list[dict[str, Any]] | None = None, error: str | None = None):
        self.sentences, self.error, self.calls = sentences or [], error, 0

    def available(self) -> bool:
        return True

    def models(self) -> list[str]:
        return [MODEL]

    def generate(self, prompt: str, schema: Any = None, **_: Any) -> LlmResult:
        self.calls += 1
        assert "| Fee |" in prompt or "| Gebühr |" in prompt  # the fact sheet is part of the prompt
        if self.error:
            raise LlmError(self.error)
        return LlmResult("", {"sentences": self.sentences})


def run(tmp_path: Path) -> tuple[World, str, list[DecisionRecord]]:
    w, pid = three_years(tmp_path)
    w.sim.advance(pid)
    return w, pid, list_decisions(w.engine, pid)


def reinvest(ds: list[DecisionRecord]) -> int:
    """1-based seq of the last dividend reinvestment (2023-06-04, hand-computed in test_sim)."""
    return [i for i, d in enumerate(ds, 1) if d.kind == "dividend_reinvest"][-1]


def test_fact_sheet_golden(tmp_path: Path) -> None:
    w, pid, ds = run(tmp_path)
    d = ds[reinvest(ds) - 1]
    sheet = build_fact_sheet(d, w.ledger.events(pid), {"S"})
    shown = {f.id: f.display for f in sheet}
    # Net dividend 1.589,18 - 155,40 tax = 1.433,78; fee 1,00; 1.432,78 / 5,00 = 286,556 sh.
    assert shown == {
        "decision.day": "04.06.2023",
        "decision.kind": "Wiederanlage",
        "decision.outcome": "Ausgeführt",
        "decision.strategy": "Zielgewicht",
        "decision.config_version": "1",
        "payload.rationale.key": "Dividende wieder anlegen",
        "payload.amount": "1.433,78",
        "payload.execution": "Einzelorder",
        "payload.fee": "1,00",
        "payload.instrument_id": "S",
        "payload.price": "5,00",
        "payload.quantity": "286,556",
        "payload.side": "Kauf",
        "payload.value": "1.432,78",
        "snapshot.S.bar_date": "04.06.2023",
        "effect.70.Buy.instrument_id": "S",
        "effect.70.Buy.price": "5,00",
        "effect.70.Buy.quantity": "286,556",
        "effect.71.Fee.amount": "1,00",
        "effect.71.Fee.instrument_id": "S",
    }


def test_dividend_decision_carries_tax_effects(tmp_path: Path) -> None:
    w, pid, ds = run(tmp_path)
    d = [x for x in ds if x.kind == "dividend" and x.day.year == 2023][0]
    shown = {f.id: f.display for f in build_fact_sheet(d, w.ledger.events(pid), {"S"})}
    taxes = {v for k, v in shown.items() if ".TaxPaid.amount" in k}
    assert taxes == {"147,30", "8,10"}  # KapESt 25 % of 589,18 -> 147,30; Soli 8,10


def test_template_is_valid_against_its_own_facts_for_every_decision(tmp_path: Path) -> None:
    w, pid, ds = run(tmp_path)
    events = w.ledger.events(pid)
    for d in ds:
        sheet = build_fact_sheet(d, events, {"S"})
        by_id = {f.id: f for f in sheet}
        for s in template_sentences(d, sheet):
            assert s.text and all(i in by_id for i in s.facts)
            assert validate_text(s.text, [by_id[i] for i in s.facts], {"S"}) == [], s.text


def sheet_of(tmp_path: Path) -> tuple[World, str, list[DecisionRecord], DecisionRecord, list[Any]]:
    w, pid, ds = run(tmp_path)
    d = ds[reinvest(ds) - 1]
    return w, pid, ds, d, build_fact_sheet(d, w.ledger.events(pid), {"S"})


def test_validator_accepts_german_formatting(tmp_path: Path) -> None:
    *_, sheet = sheet_of(tmp_path)
    ok = [{"text": "Am 04.06.2023 wurden 286,556 Anteile S für 1.432,78 gekauft, Gebühr 1,00.",
           "facts": ["decision.day", "payload.quantity", "payload.value", "payload.fee",
                     "payload.instrument_id"]}]  # fmt: skip
    assert validate_sentences(ok, sheet, {"S"}) == []
    iso = [{"text": "Stichtag 2023-06-04, Kurs 5,0.", "facts": ["decision.day", "payload.price"]}]
    assert validate_sentences(iso, sheet, {"S"}) == []


@pytest.mark.parametrize(
    ("text_", "code"),
    [
        ("Es wurden 287 Anteile S gekauft.", "number_not_in_facts"),  # extra number
        ("Es wurden 286.556 Anteile S gekauft.", "number_not_in_facts"),  # English format
        ("Am 05.06.2023 wurden 286,556 Anteile S gekauft.", "date_not_in_facts"),  # wrong date
        ("Am 4. Juli 2023 wurden 286,556 Anteile S gekauft.", "date_not_in_facts"),
        ("Es wurden 286,556 Anteile XYZ gekauft.", "instrument_not_in_facts"),  # unknown ticker
        ("Es wurden 286,556 Anteile SAP gekauft.", "instrument_not_in_facts"),
    ],
)
def test_validator_rejects_invented_content(tmp_path: Path, text_: str, code: str) -> None:
    *_, sheet = sheet_of(tmp_path)
    items = [
        {"text": text_, "facts": ["decision.day", "payload.quantity", "payload.instrument_id"]}
    ]
    assert code in {v["code"] for v in validate_sentences(items, sheet, {"S", "SAP"})}


def test_validator_requires_citations_and_known_ids(tmp_path: Path) -> None:
    *_, sheet = sheet_of(tmp_path)

    def codes(items: list[dict[str, Any]]) -> set[str]:
        return {v["code"] for v in validate_sentences(items, sheet, {"S"})}

    assert codes([{"text": "Es wurde gekauft.", "facts": []}]) == {"no_citation"}
    assert "unknown_fact" in codes([{"text": "Es wurde gekauft.", "facts": ["nope"]}])
    # A true number that the sentence does not cite is still not allowed.
    assert "number_not_in_facts" in codes([{"text": "Gebühr 1,00.", "facts": ["decision.day"]}])
    assert codes([]) == {"empty"}


def seq_rows(w: World) -> int:
    with w.engine.connect() as c:
        return int(c.execute(text("SELECT count(*) FROM decision_explanation")).scalar_one())


def test_llm_explanation_cached_and_decision_untouched(tmp_path: Path) -> None:
    w, pid, ds, d, _ = sheet_of(tmp_path)
    seq = ds.index(d) + 1
    good = [{"text": "Am 04.06.2023 wurden 286,556 Anteile S gekauft.",
             "facts": ["decision.day", "payload.quantity", "payload.instrument_id"]}]  # fmt: skip
    p = FakeProvider(good)
    events = w.ledger.events(pid)
    first = explain(w.engine, d, seq, events, provider=p, model=MODEL)
    assert (first.source, first.fallback_reason, first.cached) == (f"llm:{MODEL}", None, False)
    assert first.sentences[0].facts == ("decision.day", "payload.quantity", "payload.instrument_id")
    again = explain(w.engine, d, seq, events, provider=p, model=MODEL)
    assert p.calls == 1 and again.cached and again.sentences == first.sentences
    assert seq_rows(w) == 1
    other = explain(w.engine, d, seq, events, provider=FakeProvider(good), model="qwen3:8b")
    assert seq_rows(w) == 2 and not other.cached  # identity includes the model
    assert list_decisions(w.engine, pid) == ds  # decision records never change
    with pytest.raises(Exception, match="immutable"), w.engine.begin() as c:
        c.execute(text("UPDATE decision_explanation SET source='x'"))


def test_invalid_llm_text_falls_back_to_template_with_reason(tmp_path: Path) -> None:
    w, pid, ds, d, _ = sheet_of(tmp_path)
    bad = [
        {
            "text": "Es wurden 999 Anteile S gekauft.",
            "facts": ["payload.quantity", "payload.instrument_id"],
        }
    ]
    p = FakeProvider(bad)
    out = explain(w.engine, d, 1, w.ledger.events(pid), provider=p, model=MODEL)
    assert out.source == "template" and out.fallback_reason == "explain.llm_rejected"
    assert out.violations == [{"code": "number_not_in_facts", "text": "999"}]
    assert "999" not in " ".join(s.text for s in out.sentences)
    explain(w.engine, d, 1, w.ledger.events(pid), provider=p, model=MODEL)
    assert p.calls == 1 and seq_rows(w) == 1  # the rejection is cached too (deterministic)


def test_llm_error_falls_back_without_caching(tmp_path: Path) -> None:
    w, pid, ds, d, _ = sheet_of(tmp_path)
    out = explain(w.engine, d, 1, w.ledger.events(pid),
                  provider=FakeProvider(error="llm.unreachable"), model=MODEL)  # fmt: skip
    assert out.source == "template" and out.fallback_reason == "explain.llm_failed:llm.unreachable"
    assert seq_rows(w) == 0
    none = explain(w.engine, d, 1, w.ledger.events(pid))
    assert none.source == "template" and none.fallback_reason is None
    assert none.prompt_version == PROMPT_VERSION


def test_api_and_mcp_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w, pid, ds = run(tmp_path)
    seq = reinvest(ds)
    client = TestClient(create_app(tmp_path))
    url = f"/api/portfolios/{pid}/decisions/{seq}/explanation"
    r = client.get(url)
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "template" and "keine Anlageberatung" in body["disclaimer"]
    ids = {f["id"] for f in body["facts"]}
    assert body["sentences"] and all(set(s["facts"]) <= ids for s in body["sentences"])
    assert client.get(f"/api/portfolios/{pid}/decisions/0/explanation").status_code == 404
    assert (
        client.get(f"/api/portfolios/{pid}/decisions/{len(ds) + 1}/explanation").status_code == 404
    )

    good = [{"text": "Gekauft wurden 286,556 Anteile S.",
             "facts": ["payload.quantity", "payload.instrument_id"]}]  # fmt: skip
    fake = FakeProvider(good)
    monkeypatch.setattr("foliosimlab.llm.status.make_provider", lambda cfg: fake)
    put = client.put("/api/settings/llm", json={"provider": "ollama", "model": MODEL})
    assert put.status_code == 200
    body = client.get(url).json()
    assert body["source"] == f"llm:{MODEL}"
    assert body["sentences"][0]["text"] == "Gekauft wurden 286,556 Anteile S."
    assert client.get(url).json()["cached"] is True

    from foliosimlab.mcp.server import make_mcp

    mcp = make_mcp(client.app)  # type: ignore[arg-type]
    import asyncio

    async def call() -> Any:
        return await mcp.call_tool("explain_decision", {"portfolio_id": pid, "seq": seq})

    res = asyncio.run(call())
    data = res[1]["data"] if isinstance(res, tuple) else res.structuredContent["data"]
    assert data["source"] == f"llm:{MODEL}" and time.time() > 0
