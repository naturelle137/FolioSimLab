"""``/api/settings/llm`` and ``/api/llm/status``: optional local language model (never required)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from foliosimlab.api.settings import _get, _put
from foliosimlab.llm import (
    LlmConfig,
    LlmError,
    LlmProvider,
    allowed_models,
    check_status,
    make_provider,
    require_allowed,
    require_loopback,
)
from foliosimlab.llm.status import ProviderName, Status

router = APIRouter()
_KEY = "llm"


class LlmSettings(BaseModel):
    provider: ProviderName = "none"
    endpoint: str = Field(default="", max_length=200)  # empty: provider default
    model: str = Field(default="", max_length=100)


class AllowedModelOut(BaseModel):
    id: str
    license: str
    source_url: str
    installed: bool | None  # None while the server cannot be asked


class LlmStatusOut(BaseModel):
    status: Status
    provider: ProviderName
    model: str
    reason: str | None  # message key
    allowed_models: list[AllowedModelOut]


def _load(request: Request) -> LlmConfig:
    stored = _get(request.app.state.engine, _KEY)
    return LlmConfig(**stored) if stored else LlmConfig()


def ready_provider(engine: Engine) -> tuple[LlmProvider, str]:
    """The configured provider and model if the model server is ready, else ``LlmError``."""
    stored = _get(engine, _KEY)
    cfg = LlmConfig(**stored) if stored else LlmConfig()
    res = check_status(cfg)
    if res.status != "ready":
        raise LlmError(res.reason or "llm.not_configured", res.status)
    return make_provider(cfg), cfg.model


@router.get("/api/settings/llm")
def get_llm_settings(request: Request) -> LlmSettings:
    cfg = _load(request)
    return LlmSettings(provider=cfg.provider, endpoint=cfg.endpoint, model=cfg.model)


@router.put("/api/settings/llm")
def put_llm_settings(body: LlmSettings, request: Request) -> LlmSettings:
    """Store the settings; non-loopback endpoints and non-allowlisted models are refused."""
    try:
        if body.endpoint:
            require_loopback(body.endpoint)
        if body.model:
            require_allowed(body.model)
    except LlmError as exc:
        raise HTTPException(422, exc.code) from exc
    _put(request.app.state.engine, _KEY, body.model_dump())
    return body


@router.get("/api/llm/status")
def get_llm_status(request: Request) -> LlmStatusOut:
    cfg = _load(request)
    res = check_status(cfg)
    return LlmStatusOut(
        status=res.status,
        provider=cfg.provider,
        model=cfg.model,
        reason=res.reason,
        allowed_models=[
            AllowedModelOut(
                id=m.id,
                license=m.license,
                source_url=m.source_url,
                installed=None if res.installed is None else m.id in res.installed,
            )
            for m in allowed_models()
        ],
    )
