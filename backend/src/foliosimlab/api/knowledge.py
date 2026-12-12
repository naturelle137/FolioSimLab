"""``/api/knowledge``: read-only documents, sections and facts with source spans."""

from __future__ import annotations

import tempfile
import threading
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path, PurePath
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from foliosimlab.api.llm import ready_provider
from foliosimlab.api.portfolios import JobOut, Jobs, _Job
from foliosimlab.data.observations import ObservationStore
from foliosimlab.knowledge import KnowledgeError, KnowledgeStore, extract_facts
from foliosimlab.llm import LlmError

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


MAX_UPLOAD = 20 * 1024 * 1024


@router.post("/api/knowledge/documents", status_code=201)
async def import_document(
    request: Request,
    entity: str,
    available_at: datetime,
    filename: str,
    title: str | None = None,
    published_at: datetime | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """Import the raw request body as a document (HTML or text; identical bytes are a no-op)."""
    for t in (available_at, published_at):
        if t is not None and t.tzinfo is None:
            raise HTTPException(422, "knowledge.naive_datetime")
    data = await request.body()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "knowledge.too_large")
    name = PurePath(filename).name or "document"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_bytes(data)
        try:
            doc, created = _store(request).import_document(
                path, entity, available_at, title=title or None, source=source or None,
                published_at=published_at,
            )  # fmt: skip
        except KnowledgeError as exc:
            raise HTTPException(422, str(exc)) from exc
    return {**_json(doc), "created": created}


@router.get("/api/knowledge/search")
def search(
    request: Request, q: str, entity: str | None = None, as_of: datetime | None = None
) -> list[dict[str, Any]]:
    try:
        hits = _store(request).search(q, entity, as_of=_as_of(as_of))
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc
    return [asdict(h) for h in hits]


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


class ExtractIn(BaseModel):
    fields: list[str] | None = None


@router.post("/api/knowledge/documents/{sha}/extract", status_code=202)
def extract_document(request: Request, sha: str, body: ExtractIn | None = None) -> JobOut:
    """Background job: LLM proposals, verified against source and XBRL (poll ``/api/jobs/{id}``)."""
    store = _store(request)
    if store.document(sha) is None:
        raise HTTPException(404, "knowledge.document_unknown")
    try:
        provider, model = ready_provider(request.app.state.engine)
    except LlmError as exc:  # nothing is written when the model is not ready
        raise HTTPException(409, "knowledge.llm_not_ready") from exc
    fields = body.fields if body else None
    obs = ObservationStore(request.app.state.data_dir)
    jobs: Jobs = request.app.state.jobs
    with jobs.lock:
        if any(j.portfolio_id == sha and j.state == "running" for j in jobs.by_id.values()):
            raise HTTPException(409, "knowledge.extract_running")
        job = _Job(uuid.uuid4().hex, sha, total=1)
        jobs.by_id[job.id] = job

    def run() -> None:
        try:
            rep = extract_facts(store, obs, provider, model, sha, fields)
            job.result = {s: rep.count(s) for s in ("accepted", "rejected", "duplicate", "invalid")}
            job.done, job.state = 1, "done"
        except KnowledgeError as exc:
            job.error_key, job.error, job.state = str(exc).split(":")[0], str(exc), "failed"
        except Exception as exc:  # keep the job inspectable instead of a dead thread
            job.error_key, job.error, job.state = "knowledge.internal_error", repr(exc), "failed"

    threading.Thread(target=run, name=f"extract-{job.id}", daemon=True).start()
    return job.out()
