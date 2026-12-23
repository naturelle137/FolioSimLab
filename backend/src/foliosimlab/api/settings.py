"""``/api/settings/...``: disclaimer acceptance, tax profile, broker fee profiles, storage info.

Settings live in the ``setting`` table (JSON values). Money and rates are
``Decimal`` and travel as strings. Fee profiles stored here override or extend
the shipped example profiles.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Engine, text

from foliosimlab.app import watch_rules
from foliosimlab.app.language import LANGUAGES, get_language, set_language
from foliosimlab.app.paths import PORTABLE_FLAG, app_base_dir
from foliosimlab.app.scheduler import (
    SchedulerSettings,
    load_settings,
    parse_run_time,
    save_settings,
)
from foliosimlab.tax.fees import EXAMPLE_PROFILES, FeeProfile
from foliosimlab.tax.profile import TaxProfile

router = APIRouter()

_DISCLAIMER, _TAX, _FEES = "disclaimer", "tax_profile", "fee_profiles"
_THEME = "theme"
ThemeSetting = Literal["system", "light", "dark", "hc-light", "hc-dark"]
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=4)]
Rate = Annotated[Decimal, Field(ge=0, le=1, max_digits=8, decimal_places=6)]


def _get(engine: Engine, key: str) -> Any:
    with engine.connect() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key = :k"), {"k": key}).fetchone()
    return None if row is None else json.loads(row[0])


def _put(engine: Engine, key: str, value: Any) -> None:
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": key, "v": json.dumps(value)},
        )


class ThemeModel(BaseModel):
    theme: ThemeSetting = "system"


def stored_theme(engine: Engine) -> ThemeSetting:
    """The persisted theme choice; unknown stored values fall back to ``system``."""
    try:
        return ThemeModel(theme=_get(engine, _THEME)).theme
    except ValueError:
        return "system"


@router.get("/api/settings/theme")
def get_theme(request: Request) -> ThemeModel:
    return ThemeModel(theme=stored_theme(request.app.state.engine))


@router.put("/api/settings/theme")
def put_theme(body: ThemeModel, request: Request) -> ThemeModel:
    _put(request.app.state.engine, _THEME, body.theme)
    return body


class DisclaimerOut(BaseModel):
    accepted: bool
    accepted_at: datetime | None = None


@router.get("/api/settings/disclaimer")
def get_disclaimer(request: Request) -> DisclaimerOut:
    stored = _get(request.app.state.engine, _DISCLAIMER)
    if stored is None:
        return DisclaimerOut(accepted=False)
    return DisclaimerOut(accepted=True, accepted_at=datetime.fromisoformat(stored["accepted_at"]))


@router.put("/api/settings/disclaimer")
def accept_disclaimer(request: Request) -> DisclaimerOut:
    """Record acceptance (idempotent: the first acceptance time is kept)."""
    engine = request.app.state.engine
    if _get(engine, _DISCLAIMER) is None:
        _put(engine, _DISCLAIMER, {"accepted_at": datetime.now(UTC).isoformat()})
    return get_disclaimer(request)


class LanguageModel(BaseModel):
    language: str

    @field_validator("language")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in LANGUAGES:
            raise ValueError("unsupported language")
        return v


@router.get("/api/settings/language")
def get_language_setting(request: Request) -> LanguageModel:
    return LanguageModel(language=get_language(request.app.state.engine))


@router.put("/api/settings/language")
def put_language_setting(body: LanguageModel, request: Request) -> LanguageModel:
    set_language(request.app.state.engine, body.language)
    return body


class WatchRuleModel(BaseModel):
    enabled: bool | None = None
    threshold: Annotated[Decimal, Field(max_digits=6, decimal_places=4)] | None = None


class WatchRulesModel(BaseModel):
    """Partial update: only the rules sent change (``year_end``, ``concentration``, ...)."""

    model_config = ConfigDict(extra="forbid")
    year_end: WatchRuleModel | None = None
    concentration: WatchRuleModel | None = None
    crisis: WatchRuleModel | None = None
    opportunity: WatchRuleModel | None = None


@router.get("/api/settings/watch-rules")
def get_watch_rules(request: Request) -> dict[str, dict[str, Any]]:
    """Hints for real depots: each rule on/off with its threshold (a fraction, ``0.20`` = 20 %)."""
    return watch_rules.get_rules(request.app.state.engine)


@router.put("/api/settings/watch-rules")
def put_watch_rules(body: WatchRulesModel, request: Request) -> dict[str, dict[str, Any]]:
    values = {
        name: getattr(body, name).model_dump(exclude_none=True)
        for name in body.model_fields_set
        if getattr(body, name) is not None
    }
    try:
        return watch_rules.save_rules(request.app.state.engine, values)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


class TaxProfileModel(BaseModel):
    church_tax_rate: Decimal = Decimal(0)
    joint: bool = False
    freistellungsauftrag_share: Decimal = Decimal(1)

    @field_validator("freistellungsauftrag_share", "church_tax_rate")
    @classmethod
    def _decimal_places(cls, v: Decimal) -> Decimal:
        if v.as_tuple().exponent < -4:  # type: ignore[operator]
            raise ValueError("at most 4 decimal places")
        return v

    def to_profile(self) -> TaxProfile:
        try:
            return TaxProfile(**self.model_dump())
        except ValueError as exc:
            raise HTTPException(422, f"settings.tax.invalid:{exc}") from exc


def _tax_profile(engine: Engine) -> TaxProfileModel:
    stored = _get(engine, _TAX)
    return TaxProfileModel() if stored is None else TaxProfileModel.model_validate(stored)


@router.get("/api/settings/tax-profile")
def get_tax_profile(request: Request) -> TaxProfileModel:
    return _tax_profile(request.app.state.engine)


@router.put("/api/settings/tax-profile")
def put_tax_profile(body: TaxProfileModel, request: Request) -> TaxProfileModel:
    body.to_profile()  # domain validation (allowed KiSt rates, share within 0..1)
    _put(request.app.state.engine, _TAX, json.loads(body.model_dump_json()))
    return body


class FeeProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    flat: Money = Decimal(0)
    percent: Rate = Decimal(0)
    minimum: Money = Decimal(0)
    maximum: Money | None = None
    savings_plan_flat: Money = Decimal(0)
    savings_plan_percent: Rate = Decimal(0)
    free_savings_plans: bool = False
    stock_savings_plan_flat: Money | None = None
    stock_savings_plan_percent: Rate | None = None
    venue_fee: Money = Decimal(0)
    stock_reinvest_flat: Money | None = None
    stock_reinvest_percent: Rate | None = None

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v

    def model_post_init(self, _ctx: Any) -> None:
        if self.maximum is not None and self.maximum < self.minimum:
            raise ValueError("maximum must not be below minimum")


class FeeProfileOut(FeeProfileIn):
    id: str
    is_example: bool

    def to_profile(self) -> FeeProfile:
        """The values as a ``FeeProfile`` (for snapshotting into a portfolio config)."""
        return FeeProfile(**self.model_dump(exclude={"id"}))


def _fee_out(pid: str, p: FeeProfile | dict[str, Any]) -> FeeProfileOut:
    if isinstance(p, FeeProfile):
        data = {k: getattr(p, k) for k in FeeProfileIn.model_fields} | {"is_example": p.is_example}
    else:
        data = p | {"is_example": False}
    return FeeProfileOut(id=pid, **data)


def fee_profiles(engine: Engine) -> list[FeeProfileOut]:
    stored: dict[str, Any] = _get(engine, _FEES) or {}
    out = {pid: _fee_out(pid, p) for pid, p in EXAMPLE_PROFILES.items()}
    for pid, data in stored.items():
        # An edited example profile keeps its example flag (its values are still invented).
        out[pid] = _fee_out(pid, data).model_copy(update={"is_example": pid in EXAMPLE_PROFILES})
    return list(out.values())


@router.get("/api/settings/fee-profiles")
def list_fee_profiles(request: Request) -> list[FeeProfileOut]:
    return fee_profiles(request.app.state.engine)


@router.put("/api/settings/fee-profiles/{profile_id}")
def put_fee_profile(profile_id: str, body: FeeProfileIn, request: Request) -> FeeProfileOut:
    """Create or replace a profile. Editing a shipped example stores an override."""
    if not _ID.match(profile_id):
        raise HTTPException(422, "settings.fees.invalid_id")
    engine = request.app.state.engine
    stored: dict[str, Any] = _get(engine, _FEES) or {}
    stored[profile_id] = json.loads(body.model_dump_json())
    _put(engine, _FEES, stored)
    return next(p for p in fee_profiles(engine) if p.id == profile_id)


class SchedulerSettingsModel(BaseModel):
    enabled: bool = True
    run_time: str = "18:00"  # local time, HH:MM

    @field_validator("run_time")
    @classmethod
    def _valid_time(cls, v: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("run_time must be HH:MM")
        return v


@router.get("/api/settings/scheduler")
def get_scheduler_settings(request: Request) -> SchedulerSettingsModel:
    s = load_settings(request.app.state.engine)
    return SchedulerSettingsModel(enabled=s.enabled, run_time=s.run_time)


@router.put("/api/settings/scheduler")
def put_scheduler_settings(
    body: SchedulerSettingsModel, request: Request
) -> SchedulerSettingsModel:
    parse_run_time(body.run_time)
    save_settings(request.app.state.engine, SchedulerSettings(body.enabled, body.run_time))
    return body


class StorageOut(BaseModel):
    data_dir: str
    portable: bool
    portable_flag: str


@router.get("/api/settings/storage")
def get_storage(request: Request) -> StorageOut:
    base = app_base_dir()
    portable = (base / PORTABLE_FLAG).is_file() and request.app.state.data_dir == base / "data"
    return StorageOut(
        data_dir=str(request.app.state.data_dir), portable=portable, portable_flag=PORTABLE_FLAG
    )
