"""``/api/settings/fred``: optional FRED API key (write-only) and availability of the source."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from foliosimlab.data import macro_fred as fred

router = APIRouter()


class FredOut(BaseModel):
    key_set: bool
    available: bool  # the source is usable only with a key


class FredIn(BaseModel):
    api_key: str | None = None  # None keeps, "" removes


def _out(request: Request) -> FredOut:
    key_set = fred.load_key(request.app.state.data_dir) is not None
    return FredOut(key_set=key_set, available=key_set)


@router.get("/api/settings/fred")
def get_fred(request: Request) -> FredOut:
    return _out(request)


@router.put("/api/settings/fred")
def put_fred(body: FredIn, request: Request) -> FredOut:
    data_dir = request.app.state.data_dir
    key = None if body.api_key is None else body.api_key.strip()
    if key and not fred.KEY_RE.fullmatch(key):
        raise HTTPException(422, "fred.key_format")  # never echo the value
    if key == "":
        fred.clear_key(data_dir)
    elif key:
        fred.save_key(data_dir, key)
    return _out(request)
