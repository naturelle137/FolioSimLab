"""``/api/settings/update-check`` and ``/api/update``: opt-in release notice (never installs)."""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, Request
from pydantic import BaseModel

from foliosimlab.app import updatecheck as uc

router = APIRouter()


class UpdateSettings(BaseModel):
    enabled: bool = False


class UpdateNotice(BaseModel):
    version: str
    url: str
    notes: str


class UpdateOut(BaseModel):
    notice: UpdateNotice | None


@router.get("/api/settings/update-check")
def get_settings(request: Request) -> UpdateSettings:
    return UpdateSettings(enabled=uc.load_state(request.app.state.engine).enabled)


@router.put("/api/settings/update-check")
def put_settings(body: UpdateSettings, request: Request) -> UpdateSettings:
    engine = request.app.state.engine
    s = uc.load_state(engine)
    if body.enabled != s.enabled:  # toggling resets the cache: due at the next tick, or forgotten
        uc.save_state(engine, uc.UpdateState(body.enabled, dismissed=s.dismissed))
    return body


@router.get("/api/update")
def get_update(request: Request) -> UpdateOut:
    n = uc.pending_notice(request.app.state.engine)
    return UpdateOut(notice=None if n is None else UpdateNotice(**n))


@router.post("/api/update/dismiss")
def dismiss(request: Request) -> UpdateOut:
    engine = request.app.state.engine
    s = uc.load_state(engine)
    if s.latest is not None:
        uc.save_state(engine, replace(s, dismissed=s.latest["version"]))
    return UpdateOut(notice=None)
