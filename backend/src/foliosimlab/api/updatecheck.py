"""``/api/settings/update-check`` and ``/api/update``: release notice and one-click update."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from foliosimlab import __version__
from foliosimlab.app import updatecheck as uc
from foliosimlab.app.updater import UpdateError, Updater

router = APIRouter()


class UpdateSettings(BaseModel):
    enabled: bool = False
    auto_install: bool = False  # only effective while ``enabled``


class UpdateNotice(BaseModel):
    version: str
    url: str
    notes: str
    installable: bool = False
    manual_reason: str | None = None  # installer | dmg | readonly | dev | platform


class LastResult(BaseModel):
    ok: bool
    version: str
    key: str
    detail: str
    at: str


class UpdateOut(BaseModel):
    notice: UpdateNotice | None
    last: LastResult | None = None  # outcome of the last update, until acknowledged


class UpdateError_(BaseModel):
    key: str
    detail: str = ""


class Previous(BaseModel):
    version: str


class UpdateStatus(BaseModel):
    running: str
    phase: str  # idle | downloading | verifying | backup | staging | restarting | failed
    version: str | None
    error: UpdateError_ | None
    last: LastResult | None
    previous: Previous | None
    installable: bool
    manual_reason: str | None


def _updater(request: Request) -> Updater:
    u: Updater = request.app.state.updater
    return u


def _settings(request: Request) -> UpdateSettings:
    s = uc.load_state(request.app.state.engine)
    return UpdateSettings(enabled=s.enabled, auto_install=s.enabled and s.auto)


@router.get("/api/settings/update-check")
def get_settings(request: Request) -> UpdateSettings:
    return _settings(request)


@router.put("/api/settings/update-check")
def put_settings(body: UpdateSettings, request: Request) -> UpdateSettings:
    engine = request.app.state.engine
    s = uc.load_state(engine)
    auto = body.enabled and body.auto_install
    if body.enabled != s.enabled:  # toggling resets the cache: due at the next tick, or forgotten
        uc.save_state(engine, uc.UpdateState(body.enabled, dismissed=s.dismissed, auto=auto))
    elif auto != s.auto:
        uc.save_state(engine, replace(s, auto=auto))
    return _settings(request)


@router.get("/api/update")
def get_update(request: Request) -> UpdateOut:
    n = uc.pending_notice(request.app.state.engine)
    u = _updater(request)
    last = u.last()
    shown = LastResult(**last) if last else None
    if n is None:
        return UpdateOut(notice=None, last=shown)
    return UpdateOut(
        last=shown,
        notice=UpdateNotice(
            version=n["version"],
            url=n["url"],
            notes=n["notes"],
            installable=u.installable,
            manual_reason=u.target.manual_reason,
        ),
    )


@router.post("/api/update/dismiss")
def dismiss(request: Request) -> UpdateOut:
    engine = request.app.state.engine
    s = uc.load_state(engine)
    if s.latest is not None:
        uc.save_state(engine, replace(s, dismissed=s.latest["version"]))
    return UpdateOut(notice=None)


def _status(u: Updater) -> UpdateStatus:
    st = u.status
    last: dict[str, Any] | None = u.last()
    prev = u.previous()
    return UpdateStatus(
        running=__version__,
        phase=st.phase,
        version=st.version,
        error=UpdateError_(key=st.key, detail=st.detail) if st.key else None,
        last=LastResult(**last) if last else None,
        previous=Previous(version=str(prev["version"])) if prev else None,
        installable=u.installable,
        manual_reason=u.target.manual_reason,
    )


def _refuse(exc: UpdateError) -> HTTPException:
    return HTTPException(409, f"update.error.{exc.key}")


@router.get("/api/update/status")
def status(request: Request) -> UpdateStatus:
    return _status(_updater(request))


@router.post("/api/update/install", status_code=202)
def install(request: Request) -> UpdateStatus:
    u = _updater(request)
    try:
        u.start()
    except UpdateError as exc:
        raise _refuse(exc) from exc
    return _status(u)


@router.post("/api/update/rollback", status_code=202)
def rollback(request: Request) -> UpdateStatus:
    u = _updater(request)
    try:
        u.rollback()
    except UpdateError as exc:
        raise _refuse(exc) from exc
    return _status(u)


@router.post("/api/update/acknowledge")
def acknowledge(request: Request) -> UpdateStatus:
    u = _updater(request)
    u.acknowledge()
    if u.status.phase == "failed":
        u.status = type(u.status)()
    return _status(u)
