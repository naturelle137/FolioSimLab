"""Opt-in Telegram notifications about the simulated portfolios (outbound only, off by default).

``Notifier`` is the port; ``TelegramNotifier`` talks to the Telegram Bot API through an injectable
``Transport`` (stdlib ``urllib`` by default, a fake in tests). The bot token lives in its own
file ``<data_dir>/secrets/telegram_token`` (mode 0600), never in the SQLite database: backups
and exports therefore cannot contain it. It is never logged: the token is part of the request
URL, so errors are reduced to a message key plus the HTTP status, never the URL or exception text.
One message is sent per scheduler run, containing only the events the user selected.
Messages are plain statements about the simulation, not investment advice.
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import Engine, text

from foliosimlab.app.language import get_language

log = logging.getLogger(__name__)

SETTING_KEY = "notifications"
EVENTS = ("daily_summary", "new_decision", "data_problem")
TOKEN_FILE = Path("secrets") / "telegram_token"
API = "https://api.telegram.org/bot{token}/sendMessage"
TIMEOUT_SECONDS = 10.0
_TOKEN_RE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")

# (url, json body, timeout) -> (HTTP status, response bytes); raises OSError when unreachable.
Transport = Callable[[str, bytes, float], tuple[int, bytes]]


class NotificationError(Exception):
    """Carries only a message key (and HTTP status), never token-bearing text."""

    def __init__(self, key: str, status: int | None = None) -> None:
        super().__init__(key)
        self.key, self.status = key, status


class Notifier(Protocol):
    def send(self, message: str) -> None: ...


def urllib_transport(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(  # noqa: S310 - fixed https URL
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, transport: Transport = urllib_transport) -> None:
        self._token, self.chat_id, self.transport = token, chat_id, transport

    def send(self, message: str) -> None:
        body = json.dumps({"chat_id": self.chat_id, "text": message}).encode()
        try:
            status, _ = self.transport(API.format(token=self._token), body, TIMEOUT_SECONDS)
        except Exception:  # network errors may echo the URL: drop the text
            raise NotificationError("notifications.unreachable") from None
        if status == 401:
            raise NotificationError("notifications.bad_token", status)
        if status != 200:
            raise NotificationError("notifications.rejected", status)


def redact(value: str) -> str:
    return _TOKEN_RE.sub("[redacted]", value)


# -- settings ----------------------------------------------------------------------------------
@dataclass
class NotificationSettings:
    enabled: bool = False
    chat_id: str = ""
    events: list[str] = field(default_factory=lambda: list(EVENTS))


def load_settings(engine: Engine) -> NotificationSettings:
    with engine.connect() as c:
        row = c.execute(
            text("SELECT value FROM setting WHERE key = :k"), {"k": SETTING_KEY}
        ).first()
    if row is None:
        return NotificationSettings()
    d = json.loads(row[0])
    return NotificationSettings(
        bool(d.get("enabled", False)),
        str(d.get("chat_id", "")),
        [e for e in d.get("events", EVENTS) if e in EVENTS],
    )


def save_settings(engine: Engine, s: NotificationSettings) -> None:
    value = json.dumps({"enabled": s.enabled, "chat_id": s.chat_id, "events": s.events})
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": SETTING_KEY, "v": value},
        )


def token_path(data_dir: Path) -> Path:
    return data_dir / TOKEN_FILE


def load_token(data_dir: Path) -> str | None:
    p = token_path(data_dir)
    return p.read_text(encoding="utf-8").strip() or None if p.is_file() else None


def save_token(data_dir: Path, token: str) -> None:
    p = token_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token)
    p.chmod(0o600)  # a pre-existing file keeps its old mode otherwise


def clear_token(data_dir: Path) -> None:
    token_path(data_dir).unlink(missing_ok=True)


def make_notifier(
    engine: Engine, data_dir: Path, transport: Transport = urllib_transport
) -> TelegramNotifier | None:
    """The configured notifier, or ``None`` when disabled or incomplete (opt-in)."""
    s, token = load_settings(engine), load_token(data_dir)
    if not (s.enabled and s.chat_id and token):
        return None
    return TelegramNotifier(token, s.chat_id, transport)


# -- message -----------------------------------------------------------------------------------
_EN_MESSAGE = {
    "summary": "Daily summary {day}: {ok} of {total} portfolios advanced ({days} trading days), "
    "run {result}.",
    "ok": "successful",
    "errors": "with errors",
    "decisions": "New decisions in the simulation: {n}.",
    "data_errors": "Data problem: {n} errors during the update ({subjects}).",
    "failed": "Advancing failed for: {ids}.",
    "footer": "Simulation, not investment advice.",
}
_DE_MESSAGE = {
    "summary": "Tageszusammenfassung {day}: {ok} von {total} Depots fortgeschrieben "
    "({days} Handelstage), Lauf {result}.",
    "ok": "erfolgreich",
    "errors": "mit Fehlern",
    "decisions": "Neue Entscheidungen in der Simulation: {n}.",
    "data_errors": "Datenproblem: {n} Fehler bei der Aktualisierung ({subjects}).",
    "failed": "Fortschreibung fehlgeschlagen für: {ids}.",
    "footer": "Simulation, keine Anlageberatung.",
}


def build_message(
    events: list[str], detail: dict[str, Any], status: str, run_day: str, lang: str = "de"
) -> str | None:
    """Text (German or English) for the selected events, or ``None`` when none applies."""
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    portfolios = detail.get("portfolios", [])
    lines: list[str] = []
    if "daily_summary" in events:
        ok = sum(1 for p in portfolios if p["status"] == "ok")
        days = sum(p.get("days", 0) for p in portfolios if p["status"] == "ok")
        lines.append(
            m["summary"].format(
                day=run_day,
                ok=ok,
                total=len(portfolios),
                days=days,
                result=m["ok"] if status == "ok" else m["errors"],
            )
        )
    n = int(detail.get("decisions", 0))
    if "new_decision" in events and n:
        lines.append(m["decisions"].format(n=n))
    if "data_problem" in events:
        errors = detail.get("data_errors", [])
        failed = [p["portfolio_id"] for p in portfolios if p["status"] == "failed"]
        if errors:
            subjects = ", ".join(sorted({e["subject"] for e in errors}))
            lines.append(m["data_errors"].format(n=len(errors), subjects=subjects))
        if failed:
            lines.append(m["failed"].format(ids=", ".join(failed)))
    if not lines:
        return None
    return "\n".join([*lines, "", m["footer"]])


def notify_run(
    engine: Engine,
    data_dir: Path,
    detail: dict[str, Any],
    status: str,
    run_day: str,
    transport: Transport = urllib_transport,
) -> dict[str, Any]:
    """Send the message for one scheduler run. Never raises; the outcome is returned so the run
    history (and with it the data status) can show it: ``sent`` | ``skipped`` | ``failed``."""
    try:
        notifier = make_notifier(engine, data_dir, transport)
        if notifier is None:
            return {"status": "skipped"}
        message = build_message(
            load_settings(engine).events, detail, status, run_day, get_language(engine)
        )
        if message is None:
            return {"status": "skipped"}
        notifier.send(message)
        return {"status": "sent"}
    except NotificationError as exc:
        log.warning("telegram notification failed: %s (HTTP %s)", exc.key, exc.status)
        return {"status": "failed", "message_key": exc.key, "http_status": exc.status}
    except Exception:  # never block the run; no exception text (could carry the token)
        log.warning("telegram notification failed: notifications.error")
        return {"status": "failed", "message_key": "notifications.error", "http_status": None}
