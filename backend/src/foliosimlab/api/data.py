"""``GET /api/data/status``, ``POST /api/data/update``, ``GET /api/data/update``."""

from __future__ import annotations

import threading
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from foliosimlab.data.ecb import ATTRIBUTION
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.service import data_status, fx_status
from foliosimlab.data.store import MarketStore
from foliosimlab.data.update import UpdateProgress, update_all

router = APIRouter()
RUNS_SHOWN = 10


class GapOut(BaseModel):
    after: date
    before: date
    days: int


class ErrorOut(BaseModel):
    provider: str
    occurred_at: str
    message_key: str
    detail: str


class InstrumentStatusOut(BaseModel):
    instrument_id: str
    name: str
    isin: str | None
    currency: str
    simulatable: bool  # false: foreign currency, portfolios with it are rejected
    state: str
    first_bar: date | None
    last_bar: date | None
    bar_count: int
    staleness_days: int | None
    gaps: list[GapOut]
    errors: list[ErrorOut]
    user_added: bool  # added by the user, not part of the starter universe
    manual: bool  # some prices were typed in by the user
    derived: bool = False  # some closes are derived from the home listing and ECB rates
    derived_days: int = 0


class FxStatusOut(BaseModel):
    base: str
    quote: str
    last_day: date | None
    staleness_days: int | None
    state: str


class RunStatusOut(BaseModel):
    """One automatic or manual run as the data status shows it."""

    id: int
    trigger: str  # daily | catchup | retry | manual
    status: str  # running | ok | failed
    started_at: str  # local time without offset
    attempt: int = 0  # number of the automatic retry, 0 for none
    retry_pending: bool = False
    message: dict[str, Any] | None = None  # outcome of the notification


class DataStatusOut(BaseModel):
    as_of: date
    instruments: list[InstrumentStatusOut]
    fx: list[FxStatusOut]
    fx_attribution: str
    runs: list[RunStatusOut] = []


class UpdateErrorOut(BaseModel):
    subject: str
    message_key: str
    detail: str


class UpdateStatusOut(BaseModel):
    state: str
    total: int
    done: int
    current: str | None
    errors: list[UpdateErrorOut]


def _run_out(run: dict[str, Any]) -> RunStatusOut:
    detail = run["detail"]
    return RunStatusOut(
        id=run["id"],
        trigger=run["trigger"],
        status=run["status"],
        started_at=run["started_at"],
        attempt=detail.get("attempt", 0),
        retry_pending=detail.get("retry_pending", False),
        message=detail.get("notification"),
    )


@router.get("/api/data/status")
def get_data_status(request: Request, as_of: date | None = None) -> DataStatusOut:
    day = date.today() if as_of is None else as_of
    engine, store = request.app.state.engine, MarketStore(request.app.state.data_dir)
    rows = data_status(engine, store, day)
    currencies = {i.currency for i in InstrumentMaster(engine).list()} - {"EUR"}
    return DataStatusOut(
        as_of=day,
        instruments=[InstrumentStatusOut.model_validate(r, from_attributes=True) for r in rows],
        fx=[
            FxStatusOut.model_validate(r, from_attributes=True)
            for r in fx_status(store, list(currencies), day)
        ],
        fx_attribution=ATTRIBUTION,
        runs=[_run_out(r) for r in request.app.state.scheduler.runs(RUNS_SHOWN)],
    )


def _progress_out(p: UpdateProgress) -> UpdateStatusOut:
    return UpdateStatusOut(
        state=p.state,
        total=p.total,
        done=p.done,
        current=p.current,
        errors=[
            UpdateErrorOut(subject=e.subject, message_key=e.message_key, detail=e.detail)
            for e in p.errors
        ],
    )


@router.post("/api/data/update", status_code=202)
def start_update(request: Request) -> UpdateStatusOut:
    """Load the starter universe and refresh market data in the background (one at a time)."""
    state = request.app.state
    with state.update_progress.lock:
        if state.update_progress.state == "running":
            raise HTTPException(409, "data.update.already_running")
        state.update_progress.state = "running"  # claimed; update_all resets the counters
    market, fx = state.provider_factory()

    def work() -> None:
        try:
            update_all(
                state.engine,
                MarketStore(state.data_dir),
                market,
                fx,
                date.today(),
                progress=state.update_progress,
            )
        except Exception:
            state.update_progress.state = "done"
            raise

    state.update_thread = threading.Thread(target=work, name="data-update", daemon=True)
    state.update_thread.start()
    return _progress_out(state.update_progress)


@router.get("/api/data/update")
def get_update(request: Request) -> UpdateStatusOut:
    return _progress_out(request.app.state.update_progress)
