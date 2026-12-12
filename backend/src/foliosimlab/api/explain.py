"""``GET /api/portfolios/{pid}/decisions/{seq}/explanation``: facts-only decision explanation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from foliosimlab.api.llm import _load
from foliosimlab.app.language import get_language
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.decisions.explain import explain
from foliosimlab.decisions.records import list_decisions
from foliosimlab.llm import status as llm_status

router = APIRouter()


def explanation(request: Request, pid: str, seq: int) -> dict[str, Any]:
    """``seq`` is the 1-based position of the decision in the portfolio's journal order."""
    engine = request.app.state.engine
    decisions = list_decisions(engine, pid)
    if not 1 <= seq <= len(decisions):
        raise HTTPException(404, "decision.not_found")
    cfg = _load(request)
    ready = llm_status.check_status(cfg).status == "ready"
    events = LedgerService(engine).events(pid)
    out = explain(
        engine, decisions[seq - 1], seq, events,
        provider=llm_status.make_provider(cfg) if ready else None, model=cfg.model,
        lang=get_language(engine),
    )  # fmt: skip
    return out.to_dict()


@router.get("/api/portfolios/{pid}/decisions/{seq}/explanation")
def get_explanation(request: Request, pid: str, seq: int) -> dict[str, Any]:
    return explanation(request, pid, seq)
