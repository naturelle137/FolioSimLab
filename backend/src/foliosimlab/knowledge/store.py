"""Append-only document store with sections, FTS5 search and span-backed facts.

Documents are identified by the SHA-256 of their original bytes and never change; sections are
immutable too. A fact points to document, section and character span with the verbatim quote.
It starts ``proposed`` and becomes ``accepted`` only if :meth:`KnowledgeStore.accept` finds the
schema valid (field, unit, period) and the quote verbatim at the span with the value inside the
quote. A failed check raises and leaves the fact ``proposed``; nothing is approximated.
Reads are point-in-time: documents and facts are visible from their ``available_at``.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.knowledge.extract import ExtractError, extract, media_type_for

SECTION_SEP = "\n\n"
STATUSES = ("proposed", "accepted", "rejected")
# Allowed fields: kind and unit rule. Currency units are ISO 4217 codes (three capitals).
NUMERIC_FIELDS: dict[str, tuple[str, ...]] = {
    "revenue": ("CCY",), "net_income": ("CCY",), "operating_income": ("CCY",),
    "total_assets": ("CCY",), "total_equity": ("CCY",), "dividend_per_share": ("CCY",),
    "eps": ("CCY",), "shares_outstanding": ("shares",), "ter": ("pct",),
    "payout_ratio": ("pct",), "distribution_yield": ("pct",),
}  # fmt: skip
TEXT_FIELDS = {"auditor", "reporting_standard", "fiscal_year_end", "isin", "index_tracked"}
PERIOD_RE = re.compile(r"^\d{4}(-(Q[1-4]|H[12]|FY)|-\d{2}-\d{2})?$")
METHOD_RE = re.compile(r"^(xbrl|manual|llm:[\w.:/-]+)$")
NUMBER_RE = re.compile(r"\d[\d.,'  ]*\d|\d")


class KnowledgeError(ValueError):
    """Carries a message key (``knowledge.*``)."""


@dataclass(frozen=True)
class Document:
    sha256: str
    title: str
    entity_id: str
    source: str | None
    published_at: datetime | None
    available_at: datetime
    media_type: str
    licence_note: str | None
    size: int
    imported_at: datetime


@dataclass(frozen=True)
class Section:
    ordinal: int
    heading: str | None
    text: str
    char_start: int
    char_end: int


@dataclass(frozen=True)
class SearchHit:
    document_sha256: str
    title: str
    entity_id: str
    section_ordinal: int
    heading: str | None
    snippet: str
    char_start: int
    char_end: int


@dataclass(frozen=True)
class Fact:
    id: str
    entity_id: str
    field: str
    value: Decimal | str
    unit: str | None
    period: str
    available_at: datetime
    document_sha256: str
    section_ordinal: int
    char_start: int
    char_end: int
    quote: str
    method: str
    confidence: Decimal | None
    status: str
    reason_key: str | None
    created_at: datetime
    decided_at: datetime | None


def _ts(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise KnowledgeError("knowledge.naive_datetime")
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def _dt(s: str | None) -> datetime | None:
    return None if s is None else datetime.fromisoformat(s)


def _document(r: Any) -> Document:
    return Document(
        r.sha256, r.title, r.entity_id, r.source, _dt(r.published_at),
        _dt(r.available_at),  # type: ignore[arg-type]
        r.media_type, r.licence_note, r.size,
        _dt(r.imported_at),  # type: ignore[arg-type]
    )  # fmt: skip


def _fact(r: Any) -> Fact:
    return Fact(
        r.id, r.entity_id, r.field,
        Decimal(r.value_decimal) if r.value_decimal is not None else r.value_text,
        r.unit, r.period,
        _dt(r.available_at),  # type: ignore[arg-type]
        r.document_sha256, r.section_ordinal, r.char_start, r.char_end, r.quote, r.method,
        Decimal(r.confidence) if r.confidence is not None else None, r.status, r.reason_key,
        _dt(r.created_at),  # type: ignore[arg-type]
        _dt(r.decided_at),
    )  # fmt: skip


def parse_numbers(quote: str) -> set[Decimal]:
    """Every number a quote can be read as (English and German separators, both readings)."""
    out: set[Decimal] = set()
    for m in NUMBER_RE.finditer(quote):
        tok = re.sub(r"[  ']", "", m.group())
        neg = m.start() > 0 and quote[m.start() - 1] in "-−"
        cands: list[str] = []
        if "," in tok and "." in tok:
            dec = "," if tok.rfind(",") > tok.rfind(".") else "."
            thou = "." if dec == "," else ","
            cands.append(tok.replace(thou, "").replace(dec, "."))
        elif "," in tok or "." in tok:
            sep = "," if "," in tok else "."
            parts = tok.split(sep)
            if len(parts) == 2:
                cands.append(f"{parts[0]}.{parts[1]}")
            if all(len(p) == 3 for p in parts[1:]):
                cands.append("".join(parts))  # thousands grouping
        else:
            cands.append(tok)
        for c in cands:
            try:
                d = Decimal(c)
            except InvalidOperation:
                continue
            out.update({d, -d} if neg else {d})
    return out


class KnowledgeStore:
    def __init__(self, engine: Engine, data_dir: Path) -> None:
        self.engine = engine
        self.docs_dir = data_dir / "documents"

    # -- documents ---------------------------------------------------------------------------
    def import_document(
        self,
        path: Path,
        entity: str,
        available_at: datetime,
        *,
        title: str | None = None,
        source: str | None = None,
        published_at: datetime | None = None,
        licence_note: str | None = None,
        media_type: str | None = None,
    ) -> tuple[Document, bool]:
        """Store ``path`` by content hash.

        Re-import of identical bytes changes nothing in the database (``False``); it only stores
        the original file again if that is missing.
        """
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        existing = self.document(sha)
        if existing is not None:
            self._write_original(sha, data)
            return existing, False
        if not entity.strip():
            raise KnowledgeError("knowledge.entity_missing")
        try:
            mt = media_type_for(path.name, media_type)
            doc_title, raw = extract(data, mt)
        except ExtractError as exc:
            raise KnowledgeError(str(exc)) from exc
        self._write_original(sha, data)
        now = datetime.now(UTC)
        rows, pos = [], 0
        for i, s in enumerate(raw, start=1):
            rows.append(
                {"d": sha, "o": i, "h": s.heading, "t": s.text, "a": pos, "b": pos + len(s.text)}
            )
            pos += len(s.text) + len(SECTION_SEP)
        with self.engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO document VALUES (:sha,:title,:e,:src,:pub,:av,:mt,:lic,:size,:imp)"
                ),
                {
                    "sha": sha, "title": title or doc_title or path.stem, "e": entity,
                    "src": source, "pub": _ts(published_at) if published_at else None,
                    "av": _ts(available_at), "mt": mt, "lic": licence_note, "size": len(data),
                    "imp": _ts(now),
                },
            )  # fmt: skip
            c.execute(
                text(
                    "INSERT INTO document_section (document_sha256, ordinal, heading, text, "
                    "char_start, char_end) VALUES (:d,:o,:h,:t,:a,:b)"
                ),
                rows,
            )
        doc = self.document(sha)
        assert doc is not None
        return doc, True

    def _write_original(self, sha: str, data: bytes) -> None:
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        target = self.docs_dir / sha
        if target.exists():
            return
        tmp = self.docs_dir / f".{sha}.{os.getpid()}.tmp"
        tmp.write_bytes(data)
        tmp.replace(target)

    def original(self, sha: str) -> bytes:
        return (self.docs_dir / sha).read_bytes()

    def document(self, sha: str) -> Document | None:
        with self.engine.connect() as c:
            r = c.execute(text("SELECT * FROM document WHERE sha256=:s"), {"s": sha}).one_or_none()
        return None if r is None else _document(r)

    def documents(self, entity: str | None = None, as_of: datetime | None = None) -> list[Document]:
        sql = (
            "SELECT * FROM document WHERE (:e IS NULL OR entity_id=:e) "
            "AND (:t IS NULL OR available_at<=:t)"
        )
        with self.engine.connect() as c:
            rows = c.execute(
                text(sql + " ORDER BY available_at, sha256"),
                {"e": entity, "t": _ts(as_of) if as_of else None},
            ).all()
        return [_document(r) for r in rows]

    def sections(self, sha: str) -> list[Section]:
        with self.engine.connect() as c:
            rows = c.execute(
                text(
                    "SELECT ordinal, heading, text, char_start, char_end FROM document_section "
                    "WHERE document_sha256=:s ORDER BY ordinal"
                ),
                {"s": sha},
            ).all()
        return [Section(*r) for r in rows]

    def search(
        self, query: str, entity: str | None = None, *, as_of: datetime, limit: int = 20
    ) -> list[SearchHit]:
        """Full-text search over sections of documents available at ``as_of``."""
        tokens = re.findall(r"\w+", query)
        if not tokens:
            raise KnowledgeError("knowledge.query_empty")
        match = " ".join(f'"{t}"' for t in tokens)
        sql = (
            "SELECT d.sha256, d.title, d.entity_id, s.ordinal, s.heading, s.char_start, "
            "s.char_end, snippet(document_section_fts, 1, '[', ']', '…', 16) AS snip "
            "FROM document_section_fts "
            "JOIN document_section s ON s.id = document_section_fts.rowid "
            "JOIN document d ON d.sha256 = s.document_sha256 "
            "WHERE document_section_fts MATCH :m AND d.available_at <= :t "
            "AND (:e IS NULL OR d.entity_id = :e) "
            "ORDER BY bm25(document_section_fts), d.sha256, s.ordinal LIMIT :n"
        )
        with self.engine.connect() as c:
            rows = c.execute(
                text(sql), {"m": match, "t": _ts(as_of), "e": entity, "n": limit}
            ).all()
        return [SearchHit(r[0], r[1], r[2], r[3], r[4], r[7], r[5], r[6]) for r in rows]

    # -- facts -------------------------------------------------------------------------------
    def propose_fact(
        self,
        *,
        document_sha256: str,
        section: int,
        char_start: int,
        char_end: int,
        quote: str,
        field: str,
        value: Decimal | str,
        unit: str | None,
        period: str,
        method: str,
        entity: str | None = None,
        available_at: datetime | None = None,
        confidence: Decimal | None = None,
    ) -> Fact:
        """Record a ``proposed`` fact. Only structure is checked here; see :meth:`accept`."""
        doc = self.document(document_sha256)
        if doc is None:
            raise KnowledgeError("knowledge.document_unknown")
        if isinstance(value, float):
            raise KnowledgeError("knowledge.value_float")
        if confidence is not None and not Decimal(0) <= confidence <= Decimal(1):
            raise KnowledgeError("knowledge.confidence_range")
        fid = uuid.uuid4().hex
        row = {
            "id": fid, "e": entity or doc.entity_id, "f": field,
            "vd": str(value) if isinstance(value, Decimal) else None,
            "vt": value if isinstance(value, str) else None, "u": unit, "p": period,
            "av": _ts(available_at or doc.available_at), "d": document_sha256, "o": section,
            "a": char_start, "b": char_end, "q": quote, "m": method,
            "c": None if confidence is None else str(confidence), "now": _ts(datetime.now(UTC)),
        }  # fmt: skip
        try:
            with self.engine.begin() as c:
                c.execute(
                    text(
                        "INSERT INTO fact VALUES (:id,:e,:f,:vd,:vt,:u,:p,:av,:d,:o,:a,:b,:q,:m,:c,"
                        "'proposed',NULL,:now,NULL)"
                    ),
                    row,
                )
        except Exception as exc:  # CHECK violations (span, value kind)
            raise KnowledgeError("knowledge.fact_invalid") from exc
        return self.fact(fid)

    def fact(self, fid: str) -> Fact:
        with self.engine.connect() as c:
            r = c.execute(text("SELECT * FROM fact WHERE id=:i"), {"i": fid}).one_or_none()
        if r is None:
            raise KnowledgeError("knowledge.fact_unknown")
        return _fact(r)

    def facts(
        self,
        entity: str | None = None,
        *,
        status: str | None = None,
        document_sha256: str | None = None,
        as_of: datetime | None = None,
    ) -> list[Fact]:
        sql = (
            "SELECT * FROM fact WHERE (:e IS NULL OR entity_id=:e) AND (:s IS NULL OR status=:s) "
            "AND (:d IS NULL OR document_sha256=:d) AND (:t IS NULL OR available_at<=:t) "
            "ORDER BY available_at, created_at, id"
        )
        with self.engine.connect() as c:
            rows = c.execute(
                text(sql),
                {
                    "e": entity,
                    "s": status,
                    "d": document_sha256,
                    "t": _ts(as_of) if as_of else None,
                },
            ).all()
        return [_fact(r) for r in rows]

    def validate(self, fact: Fact) -> None:
        """Raise :class:`KnowledgeError` (message key) unless the fact passes every check."""
        if isinstance(fact.value, Decimal):
            units = NUMERIC_FIELDS.get(fact.field)
            if units is None:
                raise KnowledgeError("knowledge.field_unknown")
            ok = (fact.unit in units) or (
                "CCY" in units and re.fullmatch(r"[A-Z]{3}", fact.unit or "")
            )
            if not ok:
                raise KnowledgeError("knowledge.unit_invalid")
        else:
            if fact.field not in TEXT_FIELDS:
                raise KnowledgeError("knowledge.field_unknown")
            if fact.unit is not None:
                raise KnowledgeError("knowledge.unit_invalid")
        if not PERIOD_RE.match(fact.period):
            raise KnowledgeError("knowledge.period_invalid")
        if not METHOD_RE.match(fact.method):
            raise KnowledgeError("knowledge.method_invalid")
        doc = self.document(fact.document_sha256)
        if doc is None:
            raise KnowledgeError("knowledge.document_unknown")
        if fact.available_at < doc.available_at:
            raise KnowledgeError("knowledge.fact_before_document")
        section = next(
            (s for s in self.sections(fact.document_sha256) if s.ordinal == fact.section_ordinal),
            None,
        )
        if section is None:
            raise KnowledgeError("knowledge.section_unknown")
        if fact.char_start < section.char_start or fact.char_end > section.char_end:
            raise KnowledgeError("knowledge.span_outside_section")
        at = section.text[fact.char_start - section.char_start : fact.char_end - section.char_start]
        if at != fact.quote:
            raise KnowledgeError("knowledge.quote_mismatch")
        if isinstance(fact.value, Decimal):
            if fact.value not in parse_numbers(fact.quote):
                raise KnowledgeError("knowledge.value_not_in_quote")
        elif fact.value not in fact.quote:
            raise KnowledgeError("knowledge.value_not_in_quote")

    def accept(self, fid: str) -> Fact:
        fact = self.fact(fid)
        if fact.status != "proposed":
            raise KnowledgeError("knowledge.fact_final")
        self.validate(fact)
        return self._decide(fid, "accepted", None)

    def reject(self, fid: str, reason_key: str) -> Fact:
        if not reason_key.strip():
            raise KnowledgeError("knowledge.reason_missing")
        if self.fact(fid).status != "proposed":
            raise KnowledgeError("knowledge.fact_final")
        return self._decide(fid, "rejected", reason_key)

    def _decide(self, fid: str, status: str, reason: str | None) -> Fact:
        with self.engine.begin() as c:
            c.execute(
                text("UPDATE fact SET status=:s, reason_key=:r, decided_at=:t WHERE id=:i"),
                {"s": status, "r": reason, "t": _ts(datetime.now(UTC)), "i": fid},
            )
        return self.fact(fid)
