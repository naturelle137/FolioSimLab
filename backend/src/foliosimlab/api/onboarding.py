"""``/api/settings/onboarding`` and ``/api/settings/theme``: first-run flow state and colour theme.

The onboarding state lives in the ``setting`` table: ``status`` is ``pending`` (never
started), ``in_progress`` (started, resumable at ``step``), ``skipped`` (dismissed, can be
resumed from Settings or an empty view) or ``done`` (never shown again). An install that
already has a simulated portfolio and no stored state counts as ``done`` - the flow is for
first-time users only. Nothing is written on read.
"""

from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import Engine, text

router = APIRouter()

STEPS = ("welcome", "tax", "data", "portfolio")
THEMES = ("light", "dark", "hc-light", "hc-dark")
_ONBOARDING, _THEME = "onboarding", "theme"

Status = Literal["pending", "in_progress", "skipped", "done"]
Step = Literal["welcome", "tax", "data", "portfolio"]
Theme = Literal["light", "dark", "hc-light", "hc-dark"]


class OnboardingModel(BaseModel):
    status: Status = "pending"
    step: Step = "welcome"


class ThemeModel(BaseModel):
    theme: Theme


def _get(engine: Engine, key: str) -> object:
    with engine.connect() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key = :k"), {"k": key}).fetchone()
    return None if row is None else json.loads(row[0])


def _put(engine: Engine, key: str, value: object) -> None:
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": key, "v": json.dumps(value)},
        )


def _has_portfolio(engine: Engine) -> bool:
    with engine.connect() as c:
        return c.execute(text("SELECT 1 FROM sim_portfolio LIMIT 1")).fetchone() is not None


def load_onboarding(engine: Engine) -> OnboardingModel:
    stored = _get(engine, _ONBOARDING)
    if stored is None:
        return OnboardingModel(status="done") if _has_portfolio(engine) else OnboardingModel()
    return OnboardingModel.model_validate(stored)


@router.get("/api/settings/onboarding")
def get_onboarding(request: Request) -> OnboardingModel:
    return load_onboarding(request.app.state.engine)


@router.put("/api/settings/onboarding")
def put_onboarding(body: OnboardingModel, request: Request) -> OnboardingModel:
    _put(request.app.state.engine, _ONBOARDING, body.model_dump())
    return body


@router.get("/api/settings/theme")
def get_theme(request: Request) -> ThemeModel:
    stored = _get(request.app.state.engine, _THEME)
    return ThemeModel(theme=stored if stored in THEMES else "light")  # type: ignore[arg-type]


@router.put("/api/settings/theme")
def put_theme(body: ThemeModel, request: Request) -> ThemeModel:
    _put(request.app.state.engine, _THEME, body.theme)
    return body
