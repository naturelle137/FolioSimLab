"""UI language setting (de/en) and the backend texts that follow it."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app import notifications as n
from foliosimlab.app.language import detect_os_language
from foliosimlab.app.server import create_app
from foliosimlab.decisions.explain import (
    build_fact_sheet,
    build_prompt,
    explain,
    template_sentences,
    validate_sentences,
    validate_text,
)
from foliosimlab.research.comparison import render_html, render_markdown
from test_comparison import report, setup
from test_explain import MODEL, FakeProvider, reinvest, run

LOCALE_VARS = ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG")


@pytest.fixture
def locale_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for v in LOCALE_VARS:
        monkeypatch.delenv(v, raising=False)
    return monkeypatch


@pytest.mark.parametrize(
    ("tag", "expected"),
    [("en_US.UTF-8", "en"), ("en-GB", "en"), ("de_DE.UTF-8", "de"), ("fr_FR", "de"), ("", "de")],
)
def test_os_locale_detection(locale_env: pytest.MonkeyPatch, tag: str, expected: str) -> None:
    if tag:
        locale_env.setenv("LANG", tag)
    assert detect_os_language() == expected


def test_first_start_follows_os_locale_and_is_then_persisted(
    tmp_path: Path, locale_env: pytest.MonkeyPatch
) -> None:
    locale_env.setenv("LANG", "en_US.UTF-8")
    c = TestClient(create_app(tmp_path))
    assert c.get("/api/settings/language").json() == {"language": "en"}
    locale_env.setenv("LANG", "de_DE.UTF-8")  # a later OS change must not flip the choice
    assert TestClient(create_app(tmp_path)).get("/api/settings/language").json() == {
        "language": "en"
    }


def test_existing_install_defaults_to_german(
    tmp_path: Path, locale_env: pytest.MonkeyPatch
) -> None:
    c = TestClient(create_app(tmp_path))
    c.put("/api/settings/disclaimer")  # accepted before the language setting existed
    locale_env.setenv("LANG", "en_US.UTF-8")
    assert c.get("/api/settings/language").json() == {"language": "de"}


def test_language_roundtrip_and_validation(tmp_path: Path) -> None:
    c = TestClient(create_app(tmp_path))
    assert c.put("/api/settings/language", json={"language": "en"}).json() == {"language": "en"}
    assert TestClient(create_app(tmp_path)).get("/api/settings/language").json() == {
        "language": "en"
    }
    assert c.put("/api/settings/language", json={"language": "fr"}).status_code == 422


def test_english_explanation_template_and_validation(tmp_path: Path) -> None:
    w, pid, ds = run(tmp_path)
    d = ds[reinvest(ds) - 1]
    sheet = build_fact_sheet(d, w.ledger.events(pid), {"S"}, "en")
    shown = {f.id: f.display for f in sheet}
    assert shown["decision.day"] == "2023-06-04"
    assert shown["payload.amount"] == "1,434.09"  # same value as the German 1.434,09
    assert shown["payload.quantity"] == "286.618"
    by_id = {f.id: f for f in sheet}
    sentences = template_sentences(d, sheet, "en")
    assert sentences[0].text.startswith("On 2023-06-04 an entry of type “Reinvestment”")
    assert sentences[0].key == "explain.tpl.header"
    for s in sentences:
        assert validate_text(s.text, [by_id[i] for i in s.facts], {"S"}, "en") == [], s.text
    good = [{"text": "The amount was 1,434.09 on 4 June 2023.",
             "facts": ["payload.amount", "snapshot.S.bar_date"]}]  # fmt: skip
    assert validate_sentences(good, sheet, {"S"}, "en") == []
    bad = [{"text": "The amount was 1,434.10.", "facts": ["payload.amount"]}]
    assert {v["code"] for v in validate_sentences(bad, sheet, {"S"}, "en")} == {
        "number_not_in_facts"
    }
    assert "Explain in English" in build_prompt(d, sheet, "en")
    assert "Erkläre auf Deutsch" in build_prompt(d, build_fact_sheet(d, [], {"S"}), "de")


def test_english_llm_explanation_is_cached_per_language(tmp_path: Path) -> None:
    w, pid, ds = run(tmp_path)
    d = ds[reinvest(ds) - 1]
    seq, events = ds.index(d) + 1, w.ledger.events(pid)
    de = [{"text": "Am 04.06.2023 wurden 286,618 Anteile S gekauft.",
           "facts": ["decision.day", "payload.quantity", "payload.instrument_id"]}]  # fmt: skip
    en = [{"text": "On 2023-06-04, 286.618 units of S were bought.",
           "facts": ["decision.day", "payload.quantity", "payload.instrument_id"]}]  # fmt: skip
    first = explain(w.engine, d, seq, events, provider=FakeProvider(de), model=MODEL)
    assert first.source == f"llm:{MODEL}" and first.to_dict()["disclaimer"].startswith(
        "Simulation und"
    )
    # the German text is not valid English output: it is rejected, never shown under "en"
    bad = explain(w.engine, d, seq, events, provider=FakeProvider(de), model=MODEL, lang="en")
    assert bad.source == "template" and bad.fallback_reason == "explain.llm_rejected"
    # (a rejection is cached per model and language, so a fresh model name is used)
    ok = explain(w.engine, d, seq, events, provider=FakeProvider(en), model="m2", lang="en")
    assert ok.violations == []
    assert ok.source == "llm:m2" and not ok.cached
    assert (
        ok.to_dict()["disclaimer"]
        == "Simulation and explanation from stored facts, not investment advice."
    )
    assert "lang" not in ok.to_dict()
    assert explain(w.engine, d, seq, events, provider=FakeProvider(de), model=MODEL).cached


def test_english_notification_message() -> None:
    detail = {
        "portfolios": [{"portfolio_id": "p1", "status": "ok", "days": 3},
                       {"portfolio_id": "p2", "status": "failed"}],
        "decisions": 2,
        "data_errors": [{"subject": "SYN1"}],
    }  # fmt: skip
    events = ["daily_summary", "new_decision", "data_problem"]
    en = n.build_message(events, detail, "ok", "2024-01-05", "en")
    assert en == (
        "Daily summary 2024-01-05: 1 of 2 portfolios advanced (3 trading days), run successful.\n"
        "New decisions in the simulation: 2.\n"
        "Data problem: 1 errors during the update (SYN1).\n"
        "Advancing failed for: p2.\n\nSimulation, not investment advice."
    )
    de = n.build_message(events, detail, "ok", "2024-01-05")
    assert de is not None and de.endswith("Simulation, keine Anlageberatung.")


def test_comparison_report_in_english(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    r = report(w, registry)
    md = render_markdown(r, "en")
    assert md.startswith("# Comparison report\n") and "Period: " in md
    assert "Vergleichsbericht" not in md
    page = render_html(r, "en")
    assert '<html lang="en"' in page and "not investment advice" in page
    assert render_markdown(r, "xx") == render_markdown(r)  # unknown languages fall back to de
