"""Opt-in Telegram notifications about the simulated portfolios (outbound only, off by default).

``Notifier`` is the port; ``TelegramNotifier`` talks to the Telegram Bot API through an injectable
``Transport`` (stdlib ``urllib`` by default, a fake in tests). The bot token lives in its own
file ``<data_dir>/secrets/telegram_token`` (mode 0600), never in the SQLite database: backups
and exports therefore cannot contain it. It is never logged: the token is part of the request
URL, so errors are reduced to a message key plus the HTTP status, never the URL or exception text.
One message is sent per scheduler run (split at Telegram's 4096 characters), containing only the
events the user selected. The daily summary describes each depot that advanced (value, change,
movers by name, next savings plan) and is silent when no depot advanced.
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
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import Engine, text

from foliosimlab.app.language import get_language
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.data.store import MarketStore
from foliosimlab.perf.depot_summary import DepotSummary, depot_summary
from foliosimlab.sim.engine import Simulator

log = logging.getLogger(__name__)

SETTING_KEY = "notifications"
EVENTS = ("daily_summary", "weekly_digest", "new_decision", "data_problem")
TOKEN_FILE = Path("secrets") / "telegram_token"
API = "https://api.telegram.org/bot{token}/sendMessage"
TIMEOUT_SECONDS = 10.0
TELEGRAM_LIMIT = 4096  # characters per message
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
    depots: list[str] | None = None  # portfolio ids in the daily summary; None: all depots
    weekly_weekday: int = 4  # weekday of the weekly digest, 0 = Monday ... 6 = Sunday (#358)
    weekly_last: str | None = None  # ISO week ("2024-W01") of the digest sent last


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
        d.get("depots"),
        min(6, max(0, int(d.get("weekly_weekday", 4)))),
        d.get("weekly_last"),
    )


def save_settings(engine: Engine, s: NotificationSettings) -> None:
    value = json.dumps(
        {
            "enabled": s.enabled,
            "chat_id": s.chat_id,
            "events": s.events,
            "depots": s.depots,
            "weekly_weekday": s.weekly_weekday,
            "weekly_last": s.weekly_last,
        }
    )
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
    "depot": 'Depot "{name}" as of {day}',
    "value": "Value: {value}",
    "value_unknown": "Value: not available (no close for: {names})",
    "change": "Change vs. {prev}: {change} ({pct})",
    "no_change": "Change vs. previous trading day: not available yet",
    "since_start": "Since start: {gain} ({pct})",
    "unrealised": "Unrealised gain vs. cost basis: {gain} ({pct})",
    "movers": "Biggest movers:",
    "mover": "- {name}: {impact}",
    "savings": "Next savings plan: {day}, {amount}",
    "savings_paused": "Savings plan paused until {month}",
    "savings_paused_open": "Savings plan paused",
    "stale": "Last known close used: {items}",
    "stale_item": "{name} of {day} ({age} d old)",
    "decisions": "New decisions in the simulation: {n}.",
    "data_errors": "Data problem: {n} errors during the update ({subjects}).",
    "failed": "Advancing failed for: {ids}.",
    "footer": "Simulation, not investment advice.",
    "test": "FolioSimLab: test message. Notifications work.",
    "nothing": "No depot to report yet.",
    "w_depot": 'Weekly digest, depot "{name}" as of {day}',
    "w_week": "Week: {change} ({pct})",
    "w_ytd": "Year {year} to date: {change} ({pct})",
    "w_na": "not available yet",
    "w_dividends": "Dividends {year} (net): {amount}",
    "w_realised": "Realised gains {year}: {amount}{est}",
    "w_taxes": "Taxes {year} (income tax, solidarity surcharge, church tax): {amount}{est}",
    "w_allowance": "Saver's allowance {year}: {used} of {total} used, {left} left{est}",
    "w_tax_na": "Realised gains, taxes and allowance: not available (price missing or case not "
    "modelled)",
    "estimate": " (estimated)",
}
_DE_MESSAGE = {
    "depot": "Depot „{name}“ – Stand {day}",
    "value": "Wert: {value}",
    "value_unknown": "Wert: nicht verfügbar (kein Kurs für: {names})",
    "change": "Veränderung zum {prev}: {change} ({pct})",
    "no_change": "Veränderung zum Vortag: noch nicht verfügbar",
    "since_start": "Seit Start: {gain} ({pct})",
    "unrealised": "Unrealisierter Gewinn ggü. Einstand: {gain} ({pct})",
    "movers": "Größte Bewegungen:",
    "mover": "- {name}: {impact}",
    "savings": "Nächster Sparplan: {day}, {amount}",
    "savings_paused": "Sparplan pausiert bis {month}",
    "savings_paused_open": "Sparplan pausiert",
    "stale": "Letzter bekannter Schlusskurs verwendet: {items}",
    "stale_item": "{name} vom {day} ({age} Tage alt)",
    "decisions": "Neue Entscheidungen in der Simulation: {n}.",
    "data_errors": "Datenproblem: {n} Fehler bei der Aktualisierung ({subjects}).",
    "failed": "Fortschreibung fehlgeschlagen für: {ids}.",
    "footer": "Simulation, keine Anlageberatung.",
    "test": "FolioSimLab: Testnachricht. Benachrichtigungen funktionieren.",
    "nothing": "Noch kein Depot zum Berichten.",
    "w_depot": "Wochenbericht Depot „{name}“ – Stand {day}",
    "w_week": "Woche: {change} ({pct})",
    "w_ytd": "Jahr {year} bis heute: {change} ({pct})",
    "w_na": "noch nicht verfügbar",
    "w_dividends": "Dividenden {year} (netto): {amount}",
    "w_realised": "Realisierte Gewinne {year}: {amount}{est}",
    "w_taxes": "Steuern {year} (Kapitalertragsteuer, Soli, Kirchensteuer): {amount}{est}",
    "w_allowance": "Sparer-Pauschbetrag {year}: {used} von {total} genutzt, {left} übrig{est}",
    "w_tax_na": "Realisierte Gewinne, Steuern und Pauschbetrag: nicht verfügbar (Kurs fehlt "
    "oder Fall nicht modelliert)",
    "estimate": " (geschätzt)",
}


def _num(value: Decimal, lang: str, places: int = 2, sign: bool = False) -> str:
    text_ = f"{value:{'+' if sign else ''},.{places}f}"
    if lang == "en":
        return text_
    return text_.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _eur(value: Decimal, lang: str, sign: bool = False) -> str:
    if lang != "en":
        return f"{_num(value, lang, sign=sign)} €"
    prefix = "-" if value < 0 else "+" if sign else ""
    return f"{prefix}€{_num(abs(value), lang)}"


def _pct(value: Decimal | None, lang: str) -> str:
    return "–" if value is None else f"{_num(value * 100, lang, sign=True)} %"


def _day(d: date, lang: str) -> str:
    return d.isoformat() if lang == "en" else d.strftime("%d.%m.%Y")


def _month(ym: str, lang: str) -> str:
    return ym if lang == "en" else f"{ym[5:]}/{ym[:4]}"


def render_depot(s: DepotSummary, lang: str = "de") -> str:
    """The block of one depot (summary lines only, no footer)."""
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    if s.day is None:
        return m["depot"].format(name=s.name, day="–")
    lines = [m["depot"].format(name=s.name, day=_day(s.day, lang))]
    if s.value is None:
        lines.append(m["value_unknown"].format(names=", ".join(s.unpriced)))
    else:
        lines.append(m["value"].format(value=_eur(s.value, lang)))
    if s.change is not None and s.previous_day is not None:
        lines.append(m["change"].format(prev=_day(s.previous_day, lang),
                                        change=_eur(s.change, lang, True),
                                        pct=_pct(s.change_pct, lang)))  # fmt: skip
    else:
        lines.append(m["no_change"])
    if s.since_start is not None:
        lines.append(m["since_start"].format(gain=_eur(s.since_start, lang, True),
                                             pct=_pct(s.since_start_pct, lang)))  # fmt: skip
    if s.unrealised is not None:
        lines.append(m["unrealised"].format(gain=_eur(s.unrealised, lang, True),
                                            pct=_pct(s.unrealised_pct, lang)))  # fmt: skip
    if s.movers:
        lines.append(m["movers"])
        lines += [m["mover"].format(name=x.name, impact=_eur(x.impact, lang, True))
                  for x in s.movers]  # fmt: skip
    ns = s.next_savings
    if ns.status == "scheduled" and ns.date is not None and ns.amount is not None:
        lines.append(m["savings"].format(day=_day(ns.date, lang), amount=_eur(ns.amount, lang)))
    elif ns.status == "paused":
        lines.append(m["savings_paused"].format(month=_month(ns.paused_until, lang))
                     if ns.paused_until else m["savings_paused_open"])  # fmt: skip
    if s.stale:
        items = "; ".join(m["stale_item"].format(name=x.name, day=_day(x.bar_date, lang),
                                                 age=x.age_days) for x in s.stale)  # fmt: skip
        lines.append(m["stale"].format(items=items))
    return "\n".join(lines)


def render_weekly(s: DepotSummary, lang: str = "de") -> str:
    """The weekly digest block of one depot (no footer): value, week and year change,
    dividends, realised gains, taxes and allowance of the year (#358)."""
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    if s.day is None:
        return m["w_depot"].format(name=s.name, day="–")
    lines = [m["w_depot"].format(name=s.name, day=_day(s.day, lang))]
    if s.value is None:
        lines.append(m["value_unknown"].format(names=", ".join(s.unpriced)))
    else:
        lines.append(m["value"].format(value=_eur(s.value, lang)))
    for key, change, pct in (
        ("w_week", s.week_change, s.week_change_pct),
        ("w_ytd", s.ytd_change, s.ytd_change_pct),
    ):
        if change is None:
            lines.append(
                m[key].format(change=m["w_na"], pct="", year=s.day.year).replace(" ()", "")
            )
        else:
            lines.append(m[key].format(change=_eur(change, lang, True), pct=_pct(pct, lang),
                                       year=s.day.year))  # fmt: skip
    if s.dividends is not None:
        amount = _eur(s.dividends.received_net, lang)
        lines.append(m["w_dividends"].format(year=s.dividends.year, amount=amount))
    r, a = s.realised, s.allowance
    if r is None or a is None:
        lines.append(m["w_tax_na"])
    else:
        est = m["estimate"] if r.estimate or a.estimate else ""
        lines.append(m["w_realised"].format(year=r.year, amount=_eur(r.gains, lang, True), est=est))
        lines.append(m["w_taxes"].format(year=r.year, amount=_eur(r.taxes, lang), est=est))
        lines.append(m["w_allowance"].format(year=a.year, used=_eur(a.used, lang),
                                             total=_eur(a.total, lang), left=_eur(a.left, lang),
                                             est=est))  # fmt: skip
    if s.stale:
        items = "; ".join(m["stale_item"].format(name=x.name, day=_day(x.bar_date, lang),
                                                 age=x.age_days) for x in s.stale)  # fmt: skip
        lines.append(m["stale"].format(items=items))
    return "\n".join(lines)


def weekly_target(run_day: date, weekday: int) -> date:
    """The latest day on or before ``run_day`` that falls on ``weekday`` (0 = Monday): the day
    after whose last trading day the weekly digest is due. A holiday on it moves the digest to
    the last trading day before it, because depots are valued as of the last stored day."""
    return run_day - timedelta(days=(run_day.weekday() - weekday) % 7)


def week_key(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


CATCH_UP_DAYS = 3  # a digest missed while the app was closed is still sent up to this late


def weekly_due(settings: NotificationSettings, run_day: date) -> date | None:
    """The target day of the digest due on ``run_day``, or ``None`` (not yet / already sent)."""
    if "weekly_digest" not in settings.events:
        return None
    target = weekly_target(run_day, settings.weekly_weekday)
    if (run_day - target).days > CATCH_UP_DAYS or settings.weekly_last == week_key(target):
        return None
    return target


def weekly_summaries(
    engine: Engine, data_dir: Path, target: date, wanted: list[str] | None
) -> list[DepotSummary]:
    """Depots as of the last stored day on or before ``target`` that lies in its week; a depot
    without a valued day in that week is left out (nothing to report)."""
    monday = target - timedelta(days=target.weekday())
    sim = _simulator(engine, data_dir)
    with engine.connect() as c:
        ids = [r[0] for r in c.execute(text("SELECT portfolio_id FROM sim_portfolio ORDER BY 1"))]
    out = []
    for i in (i for i in ids if wanted is None or i in wanted):
        s = depot_summary(engine, MarketStore(data_dir), sim, i, target)
        if s.day is not None and s.day >= monday:
            out.append(s)
    return out


def chunk(blocks: list[str], footer: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """Pack blocks (separated by an empty line) into messages of at most ``limit`` characters;
    the last one ends with the footer. A single block longer than the limit is cut."""
    room = limit - len(footer) - 2
    parts: list[str] = []
    cur = ""
    for block in blocks:
        block = block[:room]
        if cur and len(cur) + 2 + len(block) > room:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n\n{block}" if cur else block
    if cur:
        parts.append(cur)
    if not parts:
        return []
    parts[-1] = f"{parts[-1]}\n\n{footer}"
    return parts


def build_messages(
    events: list[str],
    detail: dict[str, Any],
    summaries: list[DepotSummary],
    lang: str = "de",
) -> list[str]:
    """Messages (German or English) for the selected events; empty when nothing is to report.

    ``summaries``: the depots to describe, already restricted to those that advanced.
    """
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    portfolios = detail.get("portfolios", [])
    blocks: list[str] = []
    if "daily_summary" in events:
        blocks += [render_depot(s, lang) for s in summaries]
    n = int(detail.get("decisions", 0))
    if "new_decision" in events and n:
        blocks.append(m["decisions"].format(n=n))
    if "data_problem" in events:
        errors = detail.get("data_errors", [])
        failed = [p["portfolio_id"] for p in portfolios if p["status"] == "failed"]
        if errors:
            subjects = ", ".join(sorted({e["subject"] for e in errors}))
            blocks.append(m["data_errors"].format(n=len(errors), subjects=subjects))
        if failed:
            blocks.append(m["failed"].format(ids=", ".join(failed)))
    return chunk(blocks, m["footer"])


def _simulator(engine: Engine, data_dir: Path) -> Simulator:
    return Simulator(LedgerService(engine), MarketStore(data_dir), engine)


def summaries_for(
    engine: Engine, data_dir: Path, only: list[str] | None = None, wanted: list[str] | None = None
) -> list[DepotSummary]:
    """Summaries of the portfolios in ``wanted`` (default: all) and, if given, in ``only``."""
    sim = _simulator(engine, data_dir)
    with engine.connect() as c:
        ids = [r[0] for r in c.execute(text("SELECT portfolio_id FROM sim_portfolio ORDER BY 1"))]
    ids = [i for i in ids if (wanted is None or i in wanted) and (only is None or i in only)]
    return [depot_summary(engine, MarketStore(data_dir), sim, i) for i in ids]


def advanced(detail: dict[str, Any]) -> list[str]:
    """Portfolios the run advanced by at least one trading day."""
    return [
        p["portfolio_id"]
        for p in detail.get("portfolios", [])
        if p["status"] == "ok" and p.get("days", 0) > 0
    ]


def preview(engine: Engine, data_dir: Path, kind: str = "daily") -> dict[str, Any]:
    """The message as it would be built from the current data (all selected depots, whether or
    not they advanced today): ``text`` (the messages joined), ``messages`` and ``summaries``."""
    s, lang = load_settings(engine), get_language(engine)
    summaries = summaries_for(engine, data_dir, wanted=s.depots)
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    render = render_weekly if kind == "weekly" else render_depot  # "weekly": as of the last day
    messages = chunk([render(x, lang) for x in summaries], m["footer"])
    if not messages:
        messages = [f"{m['nothing']}\n\n{m['footer']}"]
    return {
        "text": "\n\n".join(messages),
        "messages": messages,
        "summaries": [x.to_dict() for x in summaries],
    }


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
        settings = load_settings(engine)
        summaries = (
            summaries_for(engine, data_dir, only=advanced(detail), wanted=settings.depots)
            if "daily_summary" in settings.events
            else []
        )
        lang = get_language(engine)
        messages = build_messages(settings.events, detail, summaries, lang)
        for message in messages:
            notifier.send(message)
        sent = bool(messages)
        target = weekly_due(settings, date.fromisoformat(run_day))
        if target is not None:
            weekly = weekly_summaries(engine, data_dir, target, settings.depots)
            m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
            for message in chunk([render_weekly(x, lang) for x in weekly], m["footer"]):
                notifier.send(message)
                sent = True
            settings.weekly_last = week_key(target)  # also when no depot had a day this week
            save_settings(engine, settings)
        return {"status": "sent" if sent else "skipped"}
    except NotificationError as exc:
        log.warning("telegram notification failed: %s (HTTP %s)", exc.key, exc.status)
        return {"status": "failed", "message_key": exc.key, "http_status": exc.status}
    except Exception:  # never block the run; no exception text (could carry the token)
        log.warning("telegram notification failed: notifications.error")
        return {"status": "failed", "message_key": "notifications.error", "http_status": None}
