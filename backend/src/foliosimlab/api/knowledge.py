"""``/api/knowledge``: read-only documents, sections and facts with source spans."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from foliosimlab.knowledge import KnowledgeStore

router = APIRouter()


def _store(request: Request) -> KnowledgeStore:
    return KnowledgeStore(request.app.state.engine, request.app.state.data_dir)


def _json(obj: Any) -> dict[str, Any]:
    out = asdict(obj)
    for k, v in out.items():
        if isinstance(v, Decimal):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
    return out


def _as_of(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        raise HTTPException(422, "knowledge.naive_datetime")
    return value


@router.get("/api/knowledge/documents")
def list_documents(
    request: Request, entity: str | None = None, as_of: datetime | None = None
) -> list[dict[str, Any]]:
    return [_json(d) for d in _store(request).documents(entity, _as_of(as_of))]


@router.get("/api/knowledge/documents/{sha}")
def get_document(request: Request, sha: str) -> dict[str, Any]:
    store = _store(request)
    doc = store.document(sha)
    if doc is None:
        raise HTTPException(404, "knowledge.document_unknown")
    return {
        **_json(doc),
        "sections": [asdict(s) for s in store.sections(sha)],
        "facts": [_json(f) for f in store.facts(document_sha256=sha)],
    }


@router.get("/api/knowledge/facts")
def list_facts(
    request: Request,
    entity: str | None = None,
    status: str | None = None,
    document: str | None = None,
    as_of: datetime | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in ("proposed", "accepted", "rejected"):
        raise HTTPException(422, "knowledge.status_invalid")
    facts = _store(request).facts(
        entity, status=status, document_sha256=document, as_of=_as_of(as_of)
    )
    return [_json(f) for f in facts]
