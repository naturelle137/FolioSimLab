"""``GET /api/scheduler/runs`` and ``POST /api/scheduler/run``."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()


class RunOut(BaseModel):
    id: int
    trigger: str  # daily | catchup | manual
    started_at: str
    finished_at: str | None
    status: str  # running | ok | failed
    detail: dict[str, Any]


@router.get("/api/scheduler/runs")
def list_runs(request: Request, limit: int = 50) -> list[RunOut]:
    return [RunOut(**r) for r in request.app.state.scheduler.runs(max(1, min(limit, 500)))]


@router.post("/api/scheduler/run", status_code=202)
def run_now(request: Request) -> dict[str, str]:
    """Start a run in the background (one at a time); the result shows up in ``runs``."""
    sched = request.app.state.scheduler
    if sched._lock.locked():
        raise HTTPException(409, "scheduler.already_running")
    threading.Thread(target=sched.run, args=("manual",), name="scheduler-run", daemon=True).start()
    return {"status": "started"}
