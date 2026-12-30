"""``/api/notifications``: opt-in Telegram settings (token write-only) and a test message."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Literal, get_args

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from foliosimlab.app import notifications as n
from foliosimlab.app import outbox
from foliosimlab.app.event_notices import recent
from foliosimlab.app.portfolio_admin import active_ids, kind_of

router = APIRouter()
PreviewKind = Literal["daily", "weekly"]
Event = Literal[
    "daily_summary", "weekly_digest", "new_decision", "data_problem", "dividend_corporate_action"
]


class NotificationsOut(BaseModel):
    enabled: bool
    chat_id: str
    events: list[Event]
    depots: list[str] | None  # portfolio ids of the daily summary; None: all depots
    weekly_weekday: int  # weekday of the weekly digest, 0 = Monday
    quiet_pct: Decimal
    stale_days: int
    portfolios: list[dict[str, str]] = []  # {id, name} of the depots to choose from
    token_set: bool
    last_result: dict[str, Any] | None = None  # outcome of the latest scheduler run's message


class NotificationsIn(BaseModel):
    enabled: bool = False
    chat_id: str = Field(default="", max_length=64)
    events: list[Event] = list(get_args(Event))
    depots: list[str] | None = None
    weekly_weekday: int = Field(default=4, ge=0, le=6)
    quiet_pct: Decimal = Field(
        default=n.DEFAULT_QUIET_PCT, ge=0, le=100, max_digits=6, decimal_places=2
    )
    stale_days: int = Field(default=n.DEFAULT_STALE_DAYS, ge=0, le=60)
    token: str | None = Field(default=None, max_length=200)  # None keeps, "" removes

    @field_validator("chat_id")
    @classmethod
    def _chat_id(cls, v: str) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"-?\d+|@[A-Za-z0-9_]{4,}", v):
            raise ValueError("chat_id must be a number or @channel")
        return v


def _out(request: Request) -> NotificationsOut:
    s = n.load_settings(request.app.state.engine)
    runs = request.app.state.scheduler.runs(1)
    return NotificationsOut(
        last_result=runs[0]["detail"].get("notification") if runs else None,
        enabled=s.enabled,
        chat_id=s.chat_id,
        events=[e for e in s.events if e in get_args(Event)],  # type: ignore[misc]
        depots=s.depots,
        weekly_weekday=s.weekly_weekday,
        quiet_pct=s.quiet_pct,
        stale_days=s.stale_days,
        portfolios=[
            {"id": i, "name": name} for i, name in n.depot_names(request.app.state.engine).items()
        ],
        token_set=n.load_token(request.app.state.data_dir) is not None,
    )


@router.get("/api/notifications")
def get_notifications(request: Request) -> NotificationsOut:
    return _out(request)


@router.put("/api/notifications")
def put_notifications(body: NotificationsIn, request: Request) -> NotificationsOut:
    data_dir = request.app.state.data_dir
    token = None if body.token is None else body.token.strip()
    if token and not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
        raise HTTPException(422, "notifications.token_format")  # never echo the value
    if token == "":
        n.clear_token(data_dir)
    elif token:
        n.save_token(data_dir, token)
    engine = request.app.state.engine
    n.save_settings(
        engine,
        n.NotificationSettings(
            body.enabled,
            body.chat_id,
            [str(e) for e in body.events],
            body.depots,
            body.quiet_pct,
            body.stale_days,
            body.weekly_weekday,
            n.load_settings(engine).weekly_last,
        ),
    )
    if body.enabled:
        outbox.unblock(engine)  # a corrected token or chat gets what still waits
    else:
        outbox.clear(engine)
    return _out(request)


@router.get("/api/notifications/preview")
def get_preview(request: Request, kind: PreviewKind = "daily") -> dict[str, Any]:
    """The message built from the current data (what \"send test message\" sends); ``kind``
    ``weekly``: the weekly digest."""
    return n.preview(request.app.state.engine, request.app.state.data_dir, kind)


@router.post("/api/notifications/test")
def send_test(request: Request, kind: PreviewKind = "daily") -> dict[str, str]:
    """Send the message built from the current data, regardless of the enable flag."""
    s = n.load_settings(request.app.state.engine)
    token = n.load_token(request.app.state.data_dir)
    if not (s.chat_id and token):
        raise HTTPException(422, "notifications.incomplete")
    transport = request.app.state.scheduler.notify_transport
    try:
        notifier = n.TelegramNotifier(token, s.chat_id, transport)
        for message in n.preview(request.app.state.engine, request.app.state.data_dir, kind)[
            "messages"
        ]:
            notifier.send(message)
    except n.NotificationError as exc:
        raise HTTPException(502, exc.key) from None
    outbox.unblock(request.app.state.engine)
    return {"status": "sent"}


def recent_notices(request: Request, portfolio_id: str, days: int = 30) -> list[dict[str, Any]]:
    """Booked dividends and corporate actions of a real depot in the last ``days`` days, newest
    first; empty for a simulation. Amounts are strings (``Decimal``)."""
    engine = request.app.state.engine
    if kind_of(engine, portfolio_id) != "real":
        return []
    found = recent(engine, request.app.state.data_dir, portfolio_id, min(max(days, 1), 366))
    return [x.to_dict() for x in reversed(found)]


@router.get("/api/portfolios/{pid}/event-notices")
def get_event_notices(request: Request, pid: str, days: int = 30) -> list[dict[str, Any]]:
    """The notices of ``recent_notices`` (also in the portfolio's ``/performance``)."""
    if pid not in active_ids(request.app.state.engine):
        raise HTTPException(404, "portfolio.not_found")
    return recent_notices(request, pid, days)
