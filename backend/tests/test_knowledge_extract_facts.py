"""LLM fact extraction: scripted fake provider, synthetic document, no network or weights."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.cli import main
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.server import create_app
from foliosimlab.data.observations import ObservationStatus, ObservationStore
from foliosimlab.data.ports import Observation
from foliosimlab.knowledge import ExtractionReport, KnowledgeError, KnowledgeStore, extract_facts
from foliosimlab.llm import LlmResult
from foliosimlab.llm.port import LlmError

HTML = """<html><body><h1>Business</h1><p>Muster AG builds widgets.</p>
<h2>Results</h2><p>Revenue was EUR 1.234,5 million in 2023.</p><p>Auditor: Beispiel Prüfung</p>
</body></html>"""
T0 = datetime(2024, 3, 1, tzinfo=UTC)
QUOTE = "Revenue was EUR 1.234,5 million"
GOOD: dict[str, Any] = {
    "field": "revenue", "value": "1234.5", "unit": "EUR", "period": "2023", "quote": QUOTE,
    "scale": 1_000_000, "section": 2,
}  # fmt: skip


class Fake:
    """Scripted provider: returns ``proposals`` for the 'Results' section only."""

    def __init__(self, proposals: list[dict[str, Any]], ready: bool = True) -> None:
        self.proposals, self.ready, self.calls = proposals, ready, 0

    def available(self) -> bool:
        return self.ready

    def models(self) -> list[str]:
        return ["fake"]

    def generate(
        self, prompt: str, schema: Any = None, *, seed: int = 0, temperature: float = 0.0
    ) -> LlmResult:
        self.calls += 1
        facts = self.proposals if "Section 2:" in prompt else []
        return LlmResult("", {"facts": facts})


class Env:
    def __init__(self, tmp: Path) -> None:
        engine = make_engine(tmp)
        run_migrations(engine)
        self.store = KnowledgeStore(engine, tmp)
        self.obs = ObservationStore(tmp)
        p = tmp / "r.html"
        p.write_text(HTML, encoding="utf-8")
        self.sha = self.store.import_document(p, "muster", T0)[0].sha256

    def run(self, *proposals: dict[str, Any], fields: list[str] | None = None) -> ExtractionReport:
        return extract_facts(
            self.store, self.obs, Fake(list(proposals)), "fake", self.sha, fields or ["revenue"]
        )

    def xbrl(self, value: str, unit: str = "EUR") -> None:
        self.obs.append(
            [
                Observation(
                    "muster", "revenue", D(value), unit, datetime(2023, 12, 31, tzinfo=UTC),
                    T0, "esef", "x", T0,
                )
            ]
        )  # fmt: skip


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_accepted_and_visible_only_after_available_at(env: Env) -> None:
    rep = env.run(GOOD)
    assert [o.status for o in rep.outcomes] == ["accepted"]
    f = env.store.facts(status="accepted")[0]
    assert f.method == "llm:fake" and f.value == D("1234.5")
    dec = datetime(2023, 12, 31, tzinfo=UTC)
    before = env.obs.as_of("muster", "revenue", T0 - timedelta(seconds=1))
    assert before.status is ObservationStatus.MISSING
    res = env.obs.as_of("muster", "revenue", T0)
    o = res.observation
    assert o and o.value == D("1234500000") and o.unit == "EUR" and o.observed_at == dec
    assert o.source == "llm:fake" and o.available_at == T0
    assert o.source_ref == f"{env.sha}:{f.char_start}-{f.char_end}|x1000000"


@pytest.mark.parametrize(
    ("change", "key"),
    [
        ({"quote": "Revenue was EUR 1.234,6 million"}, "knowledge.quote_mismatch"),
        ({"value": "999"}, "knowledge.value_not_in_quote"),
        ({"char_start": 3}, "knowledge.quote_mismatch"),  # wrong span
        ({"section": 1}, "knowledge.quote_mismatch"),  # claims another section
        ({"unit": "euro"}, "knowledge.unit_invalid"),
        ({"period": "last year"}, "knowledge.period_invalid"),
        ({"field": "eps"}, "knowledge.reject.field_not_requested"),
    ],
)
def test_rejections_keep_reason_and_write_nothing(
    env: Env, change: dict[str, Any], key: str
) -> None:
    rep = env.run({**GOOD, **change})
    assert rep.outcomes[0].reason_key == key
    f = env.store.facts()[0]
    assert f.status == "rejected" and f.reason_key == key
    assert env.obs.as_of("muster", "revenue", T0).status is ObservationStatus.MISSING


def test_xbrl_mismatch_rejected_and_match_recorded(env: Env) -> None:
    env.xbrl("1500000000")
    rep = env.run(GOOD)
    assert rep.outcomes[0].reason_key == "knowledge.reject.xbrl_mismatch"
    assert env.store.facts()[0].reason_key == "knowledge.reject.xbrl_mismatch"


def test_xbrl_match_within_rounding(env: Env) -> None:
    env.xbrl("1234512345")  # stated 1,234.5 million: ±0.05 million tolerance
    rep = env.run(GOOD)
    assert rep.outcomes[0].status == "accepted" and rep.outcomes[0].xbrl_match


def test_xbrl_just_outside_rounding_and_unit(env: Env) -> None:
    env.xbrl("1234560000")
    assert env.run(GOOD).outcomes[0].reason_key == "knowledge.reject.xbrl_mismatch"


def test_xbrl_unit_mismatch(tmp_path: Path) -> None:
    e = Env(tmp_path)
    e.xbrl("1234500000", "USD")
    assert e.run(GOOD).outcomes[0].reason_key == "knowledge.reject.xbrl_mismatch"


def test_idempotent_rerun(env: Env) -> None:
    env.run(GOOD)
    rep = env.run(GOOD)
    assert [o.status for o in rep.outcomes] == ["duplicate"]
    assert len(env.store.facts()) == 1
    assert len(list((env.obs.root).glob("*.parquet"))) == 1


def test_text_fact_accepted_without_observation(env: Env) -> None:
    p = {"field": "auditor", "value": "Beispiel Prüfung", "unit": None, "period": "2023",
         "quote": "Auditor: Beispiel Prüfung"}  # fmt: skip
    rep = env.run(p, fields=["auditor"])
    assert rep.outcomes[0].status == "accepted"
    assert not env.obs.root.exists()


def test_float_or_garbage_proposal_is_invalid_not_recorded(env: Env) -> None:
    rep = env.run({**GOOD, "value": "abc"}, {"field": 3})
    assert [o.status for o in rep.outcomes] == ["invalid", "invalid"]
    assert env.store.facts() == []


def test_llm_not_ready_writes_nothing(env: Env) -> None:
    with pytest.raises(KnowledgeError, match="knowledge.llm_not_ready"):
        extract_facts(env.store, env.obs, Fake([GOOD], ready=False), "fake", env.sha)
    assert env.store.facts() == []


def test_llm_failure_midway_writes_nothing(env: Env) -> None:
    class Boom(Fake):
        def generate(self, *a: Any, **k: Any) -> LlmResult:
            if self.calls:
                raise LlmError("llm.timeout")
            self.calls += 1
            return LlmResult("", {"facts": [GOOD]})

    with pytest.raises(KnowledgeError, match="llm.timeout"):
        extract_facts(env.store, env.obs, Boom([]), "fake", env.sha, ["revenue"])
    assert env.store.facts() == []


def test_unknown_document_and_field(env: Env) -> None:
    with pytest.raises(KnowledgeError, match="document_unknown"):
        extract_facts(env.store, env.obs, Fake([]), "fake", "0" * 64)
    with pytest.raises(KnowledgeError, match="field_unknown"):
        env.run(fields=["bogus"])


def test_api_and_cli_llm_not_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    app = create_app(tmp_path)
    e = Env(tmp_path)
    c = TestClient(app)
    r = c.post(f"/api/knowledge/documents/{e.sha}/extract")
    assert r.status_code == 409 and r.json()["detail"] == "knowledge.llm_not_ready"
    assert c.post("/api/knowledge/documents/nope/extract").status_code == 404
    assert main(["knowledge", "extract", "--document", e.sha]) == 1
    assert e.store.facts() == []


def test_api_job_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    import foliosimlab.api.knowledge as api

    e = Env(tmp_path)
    monkeypatch.setattr(api, "ready_provider", lambda _engine: (Fake([GOOD]), "fake"))
    c = TestClient(create_app(tmp_path))
    r = c.post(f"/api/knowledge/documents/{e.sha}/extract", json={"fields": ["revenue"]})
    assert r.status_code == 202
    for _ in range(100):
        j = c.get(f"/api/jobs/{r.json()['job_id']}").json()
        if j["state"] != "running":
            break
        time.sleep(0.05)
    assert j["state"] == "done" and j["result"]["accepted"] == 1
    assert len(e.store.facts(status="accepted")) == 1
