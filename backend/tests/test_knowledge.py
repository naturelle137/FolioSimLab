"""Knowledge layer: hash identity, append-only triggers, FTS with as_of, span validation, API."""

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from foliosimlab.app.cli import main
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.server import create_app
from foliosimlab.knowledge import Fact, KnowledgeError, KnowledgeStore
from foliosimlab.knowledge.store import parse_numbers

HTML = """<html><head><title>Synthetic Annual Report</title><style>p{}</style></head><body>
<h1>Business</h1><p>Muster AG builds   widgets.</p>
<h2>Results</h2><p>Revenue was EUR 1.234,5 million in 2023.</p><p>Auditor: Beispiel Prüfung</p>
</body></html>"""
T0 = datetime(2024, 3, 1, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> KnowledgeStore:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    return KnowledgeStore(engine, tmp_path)


@pytest.fixture
def html(tmp_path: Path) -> Path:
    p = tmp_path / "report.html"
    p.write_text(HTML, encoding="utf-8")
    return p


def test_import_hash_identity_and_noop(store: KnowledgeStore, html: Path, tmp_path: Path) -> None:
    doc, new = store.import_document(html, "muster", T0, licence_note="synthetic")
    assert new and doc.sha256 == hashlib.sha256(html.read_bytes()).hexdigest()
    assert doc.title == "Synthetic Annual Report" and doc.media_type == "text/html"
    assert (tmp_path / "documents" / doc.sha256).read_bytes() == html.read_bytes()
    again, new2 = store.import_document(html, "muster", datetime(2030, 1, 1, tzinfo=UTC))
    assert not new2 and again == doc
    assert len(store.documents()) == 1 and len(store.sections(doc.sha256)) == 2


def test_reimport_restores_missing_original(
    store: KnowledgeStore, html: Path, tmp_path: Path
) -> None:
    doc, _ = store.import_document(html, "muster", T0)
    (tmp_path / "documents" / doc.sha256).unlink()
    again, new = store.import_document(html, "other", datetime(2030, 1, 1, tzinfo=UTC))
    assert not new and again == doc and store.documents() == [doc]
    assert store.original(doc.sha256) == html.read_bytes()


def test_sections_and_offsets(store: KnowledgeStore, html: Path) -> None:
    doc, _ = store.import_document(html, "muster", T0)
    s1, s2 = store.sections(doc.sha256)
    assert (s1.heading, s1.text) == ("Business", "Business\nMuster AG builds widgets.")
    assert s2.heading == "Results" and s2.text.startswith("Results\nRevenue was EUR")
    assert (s1.char_start, s1.char_end) == (0, len(s1.text))
    assert s2.char_start == len(s1.text) + 2  # two-character separator


def test_plain_text_pages_and_unsupported(store: KnowledgeStore, tmp_path: Path) -> None:
    txt = tmp_path / "a.txt"
    txt.write_bytes(b"page one\r\nline\x0c\x0cpage three  \n")
    doc, _ = store.import_document(txt, "e", T0)
    assert [s.text for s in store.sections(doc.sha256)] == ["page one\nline", "page three"]
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    with pytest.raises(KnowledgeError, match="knowledge.pdf_not_supported"):
        store.import_document(pdf, "e", T0)
    assert len(store.documents()) == 1


def test_append_only_triggers(store: KnowledgeStore, html: Path) -> None:
    doc, _ = store.import_document(html, "muster", T0)
    fact = _propose(store, doc.sha256, "Revenue was EUR 1.234,5 million", D("1234.5"))
    stmts = [
        "UPDATE document SET title='x'", "DELETE FROM document",
        "UPDATE document_section SET text='x'", "DELETE FROM document_section",
        "DELETE FROM fact", "UPDATE fact SET quote='x'", "UPDATE fact SET value_decimal='1'",
    ]  # fmt: skip
    for sql in stmts:
        with pytest.raises(DBAPIError, match="immutable"), store.engine.begin() as c:
            c.execute(text(sql))
    store.accept(fact.id)
    with pytest.raises(DBAPIError, match="immutable"), store.engine.begin() as c:
        c.execute(text("UPDATE fact SET status='rejected'"))


def test_fts_search_respects_as_of_and_entity(store: KnowledgeStore, html: Path) -> None:
    doc, _ = store.import_document(html, "muster", T0)
    hits = store.search("widgets", as_of=T0)
    assert [(h.document_sha256, h.section_ordinal) for h in hits] == [(doc.sha256, 1)]
    assert "[widgets]" in hits[0].snippet
    assert store.search("widgets", as_of=datetime(2024, 2, 29, tzinfo=UTC)) == []
    assert store.search("widgets", "other", as_of=T0) == []
    assert store.search("prüfung auditor", as_of=T0)[0].section_ordinal == 2
    assert [h.section_ordinal for h in store.search("business", as_of=T0)] == [1]  # heading
    assert store.search('"unbalanced AND (', as_of=T0) == []  # operators are not interpreted
    with pytest.raises(KnowledgeError, match="query_empty"):
        store.search("  ", as_of=T0)
    with pytest.raises(KnowledgeError, match="naive_datetime"):
        store.search("x", as_of=datetime(2024, 1, 1))


def _propose(
    store: KnowledgeStore,
    sha: str,
    quote: str,
    value: D | str,
    *,
    field: str = "revenue",
    **kw: object,
) -> Fact:
    s = next(s for s in store.sections(sha) if quote in s.text)
    a = s.char_start + s.text.index(quote)
    args: dict[str, Any] = dict(
        document_sha256=sha, section=s.ordinal, char_start=a, char_end=a + len(quote), quote=quote,
        field=field, value=value, unit="EUR", period="2023-FY", method="manual",
    )  # fmt: skip
    args.update(kw)
    return store.propose_fact(**args)


def test_fact_accept_with_valid_span(store: KnowledgeStore, html: Path) -> None:
    doc, _ = store.import_document(html, "muster", T0)
    f = _propose(store, doc.sha256, "Revenue was EUR 1.234,5 million", D("1234.5"))
    assert f.status == "proposed" and f.entity_id == "muster" and f.available_at == T0
    done = store.accept(f.id)
    assert done.status == "accepted" and done.decided_at is not None
    assert store.facts("muster", status="accepted") == [done]
    with pytest.raises(KnowledgeError, match="fact_final"):
        store.reject(f.id, "knowledge.reason.late")


@pytest.mark.parametrize(
    ("quote_edit", "value", "kw", "key"),
    [
        (lambda q: q.replace("1.234,5", "9.999,9"), D("9999.9"), {}, "quote_mismatch"),
        (None, D("1999"), {}, "value_not_in_quote"),
        (None, D("1234.5"), {"unit": "euros"}, "unit_invalid"),
        (None, D("1234.5"), {"field": "bogus"}, "field_unknown"),
        (None, D("1234.5"), {"period": "last year"}, "period_invalid"),
        (None, D("1234.5"), {"method": "guess"}, "method_invalid"),
        (None, D("1234.5"), {"available_at": datetime(2024, 1, 1, tzinfo=UTC)}, "fact_before"),
        (None, "1.234,5", {}, "field_unknown"),  # text value for a numeric field
        (None, D("1234.5"), {"section": 1}, "span_outside_section"),
    ],
)
def test_fact_validation_rejects(
    store: KnowledgeStore,
    html: Path,
    quote_edit: Callable[[str], str] | None,
    value: D | str,
    kw: dict[str, Any],
    key: str,
) -> None:
    doc, _ = store.import_document(html, "muster", T0)
    quote = "Revenue was EUR 1.234,5 million"
    f = _propose(store, doc.sha256, quote, value, **kw)
    if quote_edit:
        f = store.propose_fact(
            document_sha256=doc.sha256, section=f.section_ordinal, char_start=f.char_start,
            char_end=f.char_end, quote=quote_edit(quote), field="revenue", value=value,
            unit="EUR", period="2023-FY", method="manual",
        )  # fmt: skip
    with pytest.raises(KnowledgeError, match=key):
        store.accept(f.id)
    assert store.fact(f.id).status == "proposed"
    rej = store.reject(f.id, f"knowledge.{key}")
    assert rej.status == "rejected" and rej.reason_key == f"knowledge.{key}"


def test_text_fact_and_structural_errors(store: KnowledgeStore, html: Path) -> None:
    doc, _ = store.import_document(html, "muster", T0)
    f = _propose(
        store, doc.sha256, "Auditor: Beispiel Prüfung", "Beispiel Prüfung",
        field="auditor", unit=None, period="2023", method="llm:local-model-1",
    )  # fmt: skip
    assert store.accept(f.id).value == "Beispiel Prüfung"
    with pytest.raises(KnowledgeError, match="document_unknown"):
        store.propose_fact(
            document_sha256="0" * 64, section=1, char_start=0, char_end=1, quote="x",
            field="revenue", value=D(1), unit="EUR", period="2023", method="manual",
        )  # fmt: skip
    with pytest.raises(KnowledgeError, match="fact_invalid"):
        store.propose_fact(
            document_sha256=doc.sha256, section=1, char_start=5, char_end=5, quote="",
            field="revenue", value=D(1), unit="EUR", period="2023", method="manual",
        )  # fmt: skip
    with pytest.raises(KnowledgeError, match="value_float"):
        store.propose_fact(
            document_sha256=doc.sha256, section=1, char_start=0, char_end=1, quote="B",
            field="revenue", value=1.5, unit="EUR", period="2023", method="manual",  # type: ignore[arg-type]
        )  # fmt: skip


def test_facts_as_of(store: KnowledgeStore, html: Path) -> None:
    doc, _ = store.import_document(html, "muster", T0)
    _propose(store, doc.sha256, "Revenue was EUR 1.234,5 million", D("1234.5"))
    assert store.facts(as_of=datetime(2024, 2, 1, tzinfo=UTC)) == []
    assert len(store.facts(as_of=T0)) == 1


def test_parse_numbers() -> None:
    assert D("1234.5") in parse_numbers("EUR 1.234,5 Mio")
    assert D("1234.5") in parse_numbers("EUR 1,234.5 m")
    assert {D("1234"), D("1.234")} <= parse_numbers("1.234")  # ambiguous: both readings
    assert D("-7") in parse_numbers("loss of -7 EUR")
    assert D("12") not in parse_numbers("note 123")


def test_api(tmp_path: Path, html: Path) -> None:
    app = create_app(tmp_path)
    c = TestClient(app)
    assert c.get("/api/knowledge/documents").json() == []
    store = KnowledgeStore(app.state.engine, tmp_path)
    doc, _ = store.import_document(html, "muster", T0, source="synthetic://report")
    f = _propose(store, doc.sha256, "Revenue was EUR 1.234,5 million", D("1234.5"))
    store.accept(f.id)
    docs = c.get("/api/knowledge/documents", params={"entity": "muster"}).json()
    assert [d["sha256"] for d in docs] == [doc.sha256] and docs[0]["source"] == "synthetic://report"
    assert c.get("/api/knowledge/documents", params={"as_of": "2024-02-01T00:00:00Z"}).json() == []
    one = c.get(f"/api/knowledge/documents/{doc.sha256}").json()
    assert len(one["sections"]) == 2 and one["facts"][0]["id"] == f.id
    assert c.get("/api/knowledge/documents/nope").json()["detail"] == "knowledge.document_unknown"
    facts = c.get("/api/knowledge/facts", params={"status": "accepted"}).json()
    assert facts[0]["value"] == "1234.5" and facts[0]["quote"] == f.quote
    assert (facts[0]["char_start"], facts[0]["char_end"]) == (f.char_start, f.char_end)
    assert c.get("/api/knowledge/facts", params={"status": "proposed"}).json() == []
    assert c.get("/api/knowledge/facts", params={"status": "x"}).status_code == 422
    assert c.get("/api/knowledge/facts", params={"as_of": "2024-01-01T00:00:00"}).status_code == 422


def test_api_import_and_search(tmp_path: Path, html: Path) -> None:
    c = TestClient(create_app(tmp_path))
    q = {"entity": "muster", "available_at": "2024-03-01T00:00:00Z", "filename": "r.html"}
    r = c.post("/api/knowledge/documents", params=q, content=html.read_bytes())
    assert (
        r.status_code == 201 and r.json()["created"] is True and r.json()["entity_id"] == "muster"
    )
    again = c.post("/api/knowledge/documents", params=q, content=html.read_bytes())
    assert again.json()["created"] is False and again.json()["sha256"] == r.json()["sha256"]
    bad = c.post("/api/knowledge/documents", params={**q, "filename": "r.pdf"}, content=b"x")
    assert bad.status_code == 422 and bad.json()["detail"] == "knowledge.pdf_not_supported"
    naive = {**q, "available_at": "2024-03-01T00:00:00"}
    assert c.post("/api/knowledge/documents", params=naive, content=b"x").status_code == 422
    hits = c.get("/api/knowledge/search", params={"q": "widgets", "as_of": "2024-03-02T00:00:00Z"})
    assert hits.json()[0]["document_sha256"] == r.json()["sha256"]
    early = c.get("/api/knowledge/search", params={"q": "widgets", "as_of": "2024-02-01T00:00:00Z"})
    assert early.json() == []
    assert c.get("/api/knowledge/search", params={"q": "!!"}).json()["detail"] == (
        "knowledge.query_empty"
    )


def test_cli(
    tmp_path: Path, html: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path / "d"))
    argv = ["knowledge", "import", str(html), "--entity", "muster", "--available-at", "2024-03-01"]
    assert main(argv) == 0
    sha = capsys.readouterr().out.split("\t")[1]
    assert main(argv) == 0 and capsys.readouterr().out.startswith("unchanged")
    assert main(["knowledge", "search", "widgets", "--as-of", "2024-03-02"]) == 0
    assert sha in capsys.readouterr().out
    assert main(["knowledge", "search", "widgets", "--as-of", "2024-02-01"]) == 0
    assert capsys.readouterr().out == ""
    assert main(["knowledge", "facts"]) == 0
    assert main(["knowledge", "search", "!!"]) == 1
    assert "query_empty" in capsys.readouterr().err
