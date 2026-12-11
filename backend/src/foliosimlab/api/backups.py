"""``/api/backups``: create, list and restore backups of the local data directory."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from foliosimlab.app import backup as svc

router = APIRouter()


class BackupOut(BaseModel):
    name: str
    created_at: datetime
    app_version: str
    schema_revision: str | None
    includes_cache: bool
    size: int


class CreateIn(BaseModel):
    include_cache: bool = False


def _out(i: svc.BackupInfo) -> BackupOut:
    return BackupOut(
        name=i.name,
        created_at=datetime.fromisoformat(i.created_at),
        app_version=i.app_version,
        schema_revision=i.schema_revision,
        includes_cache=i.includes_cache,
        size=i.size,
    )


@router.get("/api/backups")
def list_backups(request: Request) -> list[BackupOut]:
    return [_out(i) for i in svc.list_backups(request.app.state.data_dir)]


@router.post("/api/backups", status_code=201)
def create_backup(request: Request, body: CreateIn | None = None) -> BackupOut:
    include = body.include_cache if body else False
    try:
        return _out(svc.create_backup(request.app.state.data_dir, include_cache=include))
    except svc.BackupError as exc:
        raise HTTPException(422, exc.key) from exc


@router.post("/api/backups/{name}/restore")
def restore_backup(name: str, request: Request) -> BackupOut | None:
    """Restore a backup from the backups folder; returns the automatic pre-restore backup."""
    known = {i.name: i for i in svc.list_backups(request.app.state.data_dir)}
    if name not in known:  # name must match a listed archive: no path traversal
        raise HTTPException(404, "backup.not_found")
    try:
        pre = svc.restore_backup(
            request.app.state.engine, request.app.state.data_dir, known[name].path
        )
    except svc.BackupError as exc:
        raise HTTPException(422, exc.key) from exc
    return _out(pre) if pre else None
