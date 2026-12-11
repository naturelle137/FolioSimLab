"""``GET /api/data/status``."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel

from foliosimlab.data.service import data_status
from foliosimlab.data.store import MarketStore

router = APIRouter()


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
    state: str
    first_bar: date | None
    last_bar: date | None
    bar_count: int
    staleness_days: int | None
    gaps: list[GapOut]
    errors: list[ErrorOut]


class DataStatusOut(BaseModel):
    as_of: date
    instruments: list[InstrumentStatusOut]


@router.get("/api/data/status")
def get_data_status(request: Request, as_of: date | None = None) -> DataStatusOut:
    day = date.today() if as_of is None else as_of
    rows = data_status(request.app.state.engine, MarketStore(request.app.state.data_dir), day)
    return DataStatusOut(
        as_of=day,
        instruments=[InstrumentStatusOut.model_validate(r, from_attributes=True) for r in rows],
    )
