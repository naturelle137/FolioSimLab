"""Opt-in Telegram notifications about the simulated portfolios (outbound only, off by default).

``Notifier`` is the port; ``TelegramNotifier`` talks to the Telegram Bot API through an injectable
``Transport`` (stdlib ``urllib`` by default, a fake in tests). The bot token lives in its own
file ``<data_dir>/secrets/telegram_token`` (mode 0600), never in the SQLite database: backups
and exports therefore cannot contain it. It is never logged: the token is part of the request
URL, so errors are reduced to a message key plus the HTTP status, never the URL or exception text.
Messages go through the outbox (``app.outbox``): what Telegram does not take is kept and sent
later, naming the day of its run. One message is sent per scheduler run (split at Telegram's
4096 characters), containing only the
events the user selected. The daily summary describes each depot that advanced (value, change,
movers by name, next savings plan) and is silent when no depot advanced or when the day was quiet
(``|day change|`` below the threshold, no warning, no new decision). Warnings (stale close older
than N trading days, manual price with its age, failed advance, no price refreshed) always send.
A trading day is a weekday: there is no exchange calendar, so holidays count as trading days
(a warning can come one day early after a holiday, never one too late).
Messages are plain statements about the simulation, not investment advice.
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import Engine, text

from foliosimlab.app import dividend_expectations as dividend_expected
from foliosimlab.app import outbox, tax_year, tax_year_text
from foliosimlab.app import savings_expectations as expectations
from foliosimlab.app import vorabpauschale_forecast as vorab
from foliosimlab.app.dividend_expectations import DividendExpectation
from foliosimlab.app.event_notices import LotView, Notice, collect, recent
from foliosimlab.app.language import get_language
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.portfolio_admin import active_ids, kind_of
from foliosimlab.app.savings_expectations import Expectation
from foliosimlab.app.shadows import short_name
from foliosimlab.app.stop_reasons import stop_text
from foliosimlab.core.ledger import LedgerState
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MANUAL, MarketStore
from foliosimlab.perf.depot_summary import (
    AlternativeDiff,
    DepotSummary,
    VsAlternatives,
    depot_summary,
)
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.opening import price_at

log = logging.getLogger(__name__)

SETTING_KEY = "notifications"
DCA = "dividend_corporate_action"  # booked dividends and corporate actions of real depots (#377)
EVENTS = ("daily_summary", "weekly_digest", "new_decision", "data_problem", DCA)
TOKEN_FILE = Path("secrets") / "telegram_token"
API = "https://api.telegram.org/bot{token}/sendMessage"
TIMEOUT_SECONDS = 10.0
DEFAULT_QUIET_PCT = Decimal(1)  # |day change| in percent below which a depot is quiet
DEFAULT_STALE_DAYS = 3  # trading days after which a held instrument's last close is stale
_ANY_AGE = 36500
TELEGRAM_LIMIT = 4096  # characters per message
_TOKEN_RE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")

# (url, json body, timeout) -> (HTTP status, response bytes); raises OSError when unreachable.
Transport = Callable[[str, bytes, float], tuple[int, bytes]]


class NotificationError(Exception):
    """Carries only a message key (and HTTP status), never token-bearing text."""

    def __init__(self, key: str, status: int | None = None, retry_after: int | None = None) -> None:
        super().__init__(key)
        self.key, self.status, self.retry_after = key, status, retry_after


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
            status, answer = self.transport(API.format(token=self._token), body, TIMEOUT_SECONDS)
        except Exception:  # network errors may echo the URL: drop the text
            raise NotificationError("notifications.unreachable") from None
        if status == 401:
            raise NotificationError("notifications.bad_token", status)
        if status == 429:
            raise NotificationError("notifications.rate_limited", status, _retry_after(answer))
        if status != 200:
            raise NotificationError("notifications.rejected", status)


def _retry_after(answer: bytes) -> int | None:
    """``parameters.retry_after`` (seconds) of a Telegram HTTP 429 answer."""
    try:
        return max(0, int(json.loads(answer)["parameters"]["retry_after"]))
    except (ValueError, KeyError, TypeError):
        return None


def redact(value: str) -> str:
    return _TOKEN_RE.sub("[redacted]", value)


# -- settings ----------------------------------------------------------------------------------
@dataclass
class NotificationSettings:
    enabled: bool = False
    chat_id: str = ""
    events: list[str] = field(default_factory=lambda: list(EVENTS))
    depots: list[str] | None = None  # portfolio ids in the daily summary; None: all depots
    quiet_pct: Decimal = DEFAULT_QUIET_PCT
    stale_days: int = DEFAULT_STALE_DAYS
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
    events = [e for e in d.get("events", EVENTS) if e in EVENTS]
    if not d.get("dca_known") and DCA not in events:  # settings saved before #377: on by default
        events.append(DCA)
    return NotificationSettings(
        bool(d.get("enabled", False)),
        str(d.get("chat_id", "")),
        events,
        d.get("depots"),
        Decimal(str(d.get("quiet_pct", DEFAULT_QUIET_PCT))),
        int(d.get("stale_days", DEFAULT_STALE_DAYS)),
        min(6, max(0, int(d.get("weekly_weekday", 4)))),
        d.get("weekly_last"),
    )


def save_settings(engine: Engine, s: NotificationSettings) -> None:
    value = json.dumps(
        {
            "enabled": s.enabled,
            "chat_id": s.chat_id,
            "events": s.events,
            "dca_known": True,
            "depots": s.depots,
            "weekly_weekday": s.weekly_weekday,
            "weekly_last": s.weekly_last,
            "quiet_pct": str(s.quiet_pct),
            "stale_days": s.stale_days,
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
    "depot": 'Depot "{name}" ({kind}) as of {day}',
    "kind_real": "real depot",
    "kind_simulation": "simulation",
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
    "expected": "Expected, not yet confirmed: savings plan {name}, {amount} of {day}",
    "stale": "Last known close used: {items}",
    "stale_item": "{name} of {day} ({age} d old)",
    "decisions": "New decisions in the simulation: {n}.",
    "data_errors": "Data problem: {n} errors during the update ({subjects}).",
    "failed_depot": 'Advancing failed for depot "{name}": {reason}',
    "failed_generic": "technical error, see the run history",
    "no_refresh": "Data problem: no price of any held instrument was refreshed in this run.",
    "warn_head": 'Warning for depot "{name}":',
    "warn_stale": "- Last close of {name} is from {day} ({age} trading days old)",
    "warn_no_price": "- No close at all for {name}",
    "warn_manual": "- Manual price for {name} of {day} ({age} days old)",
    "warn_manual_undated": "- Manual price for {name} (set at the start of the depot)",
    "warn_expected": "- Savings plan {name} of {day} ({amount}) is still unconfirmed "
    "({age} trading days): enter the broker's execution or mark it failed",
    "footer": "Simulation, not investment advice.",
    "late": "Delivered late: message of the run on {day}.",
    "v_head": 'Depot "{name}": Vorabpauschale {year}, debited by the broker in early {next} '
    "(estimate)",
    "v_fund": "- {name}: Vorabpauschale {vorab}, tax without allowance {tax}",
    "v_fund_na": "- {name}: not modelled ({reason})",
    "v_reason_basiszins": "no Basiszins for the year",
    "v_reason_fund_type": "fund type unknown",
    "v_reason_currency": "currency not modelled",
    "v_reason_price": "price missing",
    "v_reason_price_history": "price history does not reach the start of the year",
    "v_not_modelled": 'Depot "{name}": Vorabpauschale {year} not modelled.',
    "v_sum_allowance": "Tax with the full saver's allowance {next}: {amount}",
    "v_sum_none": "Tax if the exemption order here is 0 EUR: {amount}",
    "v_covered": "Cash {cash}: enough, also without an exemption order here.",
    "v_short": "Cash {cash}: not enough without an exemption order here, {missing} missing.",
    "v_short_covered": "With the full saver's allowance it is enough.",
    "v_unknown": "Cash {cash}: cannot be checked, not every fund is modelled.",
    "v_partial": "The sums leave out the funds that are not modelled.",
    "v_upper": "Positions taken over this year count as held all year and earlier "
    "distributions are unknown: an upper estimate.",
    "v_debit": 'Depot "{name}": Vorabpauschale {year} recorded: {amount} debited on {day}.',
    "v_debit_none": 'Depot "{name}": Vorabpauschale {year} marked as not debited (0.00 EUR).',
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
    "w_vs": "Your depot vs. alternatives since {takeover} (after tax if sold): best {best}, "
    "worst {worst}",
    "w_vs_one": "Your depot vs. alternatives since {takeover} (after tax if sold): {best}",
    "w_vs_na": "Your depot vs. alternatives: not available yet (still computing, or a price or "
    "tax calculation is missing)",
    "w_tax_na": "Realised gains, taxes and allowance: not available (price missing or case not "
    "modelled)",
    "estimate": " (estimated)",
    "n_head": 'Depot "{name}": dividends and corporate actions of {day}',
    "n_dividend": "Dividend {name}",
    "n_dividend_expected": "Dividend {name}: expected, not yet confirmed",
    "n_withholding_expected": "Foreign withholding tax: {amount}",
    "n_expected_hint": "Nothing is booked until you confirm the broker's credit.",
    "expected_dividend": "Expected, not yet confirmed: dividend {name} of {day}: gross {gross}, "
    "withholding {withholding}, net {net}",
    "warn_dividend": "- Dividend {name} of {day} (net about {amount}) is still unconfirmed "
    "after {age} trading days",
    "n_gross": "Gross: {amount}",
    "n_withholding": "Foreign withholding tax: {amount} (creditable: {credit})",
    "n_withholding_na": "Foreign withholding tax: {amount} (creditable part: not modelled)",
    "n_taxes": "Income tax {kapest}, solidarity surcharge {soli}, church tax {kist}{est}",
    "n_net": "Net: {amount}",
    "n_allowance": "Saver's allowance used by it: {used}; left in {year}: {left}{est}",
    "n_allowance_na": "Saver's allowance: not available (case not modelled)",
    "n_paid_out": "Paid out: {amount}",
    "n_reinvested": "Reinvested: {amount}",
    "n_rule_below_minimum": "Rule: net below the minimum of {minimum}, paid out instead",
    "n_rule_minimum_reached": "Rule: net reaches the minimum of {minimum}, reinvested",
    "n_split": "Split {name}, ratio {ratio}",
    "n_reverse_split": "Reverse split {name}, ratio {ratio}",
    "n_spin_off": "Spin-off from {name}: {ratio} new share(s) per share, {share} of the cost "
    "basis moves to the new shares",
    "n_stock_merger": "Merger {name}: {ratio} new share(s) per share",
    "n_cash_merger": "Cash buy-out {name}",
    "n_delisting": "Delisting {name}",
    "n_cash": "Cash received: {amount}",
    "n_before": "Before:",
    "n_after": "After:",
    "n_none": "- no shares",
    "n_lot": "- {day}: {qty} units, cost basis {cost}",
    "n_lot_unknown": "- acquired: unknown: {qty} units, cost basis {cost}",
    "n_lots_more": "- … and {n} more lots",
    "n_new": "New: {name}, booked value (cost basis):",
    "n_not_modelled": "Corporate action {action} of {name}: not modelled ({reason}), nothing "
    "was booked.",
    "r_spin_off_data_incomplete": "data incomplete",
    "r_stock_merger_data_incomplete": "data incomplete",
    "r_currency_not_modelled": "currency not modelled",
    "r_instrument_type_not_modelled": "instrument type not modelled",
    "r_child_instrument_unknown": "new instrument unknown",
    "r_late_action_position_changed": "position changed since the ex-date",
    "r_late_action_received_share_changed": "received shares changed since the ex-date",
    "r_other": "reason in the decision log",
    "a_split": "split",
    "a_spin_off": "spin-off",
    "a_stock_merger": "merger",
    "a_cash_merger": "cash buy-out",
    "a_delisting": "delisting",
}
_DE_MESSAGE = {
    "depot": "Depot „{name}“ ({kind}) – Stand {day}",
    "kind_real": "Echtdepot",
    "kind_simulation": "Simulation",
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
    "expected": "Erwartet, noch nicht bestätigt: Sparplan {name}, {amount} vom {day}",
    "stale": "Letzter bekannter Schlusskurs verwendet: {items}",
    "stale_item": "{name} vom {day} ({age} Tage alt)",
    "decisions": "Neue Entscheidungen in der Simulation: {n}.",
    "data_errors": "Datenproblem: {n} Fehler bei der Aktualisierung ({subjects}).",
    "failed_depot": "Fortschreibung für Depot „{name}“ fehlgeschlagen: {reason}",
    "failed_generic": "technischer Fehler, Details im Laufprotokoll",
    "no_refresh": "Datenproblem: In diesem Lauf wurde kein Kurs eines gehaltenen Wertpapiers "
    "aktualisiert.",
    "warn_head": "Warnung zu Depot „{name}“:",
    "warn_stale": "- Letzter Schlusskurs von {name} ist vom {day} ({age} Handelstage alt)",
    "warn_no_price": "- Kein Schlusskurs für {name} vorhanden",
    "warn_manual": "- Manueller Kurs für {name} vom {day} ({age} Tage alt)",
    "warn_manual_undated": "- Manueller Kurs für {name} (zum Depotstart gesetzt)",
    "warn_expected": "- Sparplan {name} vom {day} ({amount}) ist noch nicht bestätigt "
    "({age} Handelstage): Ausführung des Brokers erfassen oder als ausgefallen markieren",
    "footer": "Simulation, keine Anlageberatung.",
    "late": "Nachträglich zugestellt: Meldung zum Lauf vom {day}.",
    "v_head": "Depot „{name}“: Vorabpauschale {year}, Abbuchung durch den Broker Anfang {next} "
    "(Schätzung)",
    "v_fund": "- {name}: Vorabpauschale {vorab}, Steuer ohne Freibetrag {tax}",
    "v_fund_na": "- {name}: nicht modelliert ({reason})",
    "v_reason_basiszins": "kein Basiszins für das Jahr",
    "v_reason_fund_type": "Fondsart unbekannt",
    "v_reason_currency": "Währung nicht modelliert",
    "v_reason_price": "Kurs fehlt",
    "v_reason_price_history": "Kurshistorie reicht nicht bis zum Jahresanfang",
    "v_not_modelled": "Depot „{name}“: Vorabpauschale {year} nicht modelliert.",
    "v_sum_allowance": "Steuer mit vollem Sparer-Pauschbetrag {next}: {amount}",
    "v_sum_none": "Steuer, falls der Freistellungsauftrag hier 0 € ist: {amount}",
    "v_covered": "Guthaben {cash}: reicht, auch ohne Freistellungsauftrag hier.",
    "v_short": "Guthaben {cash}: reicht ohne Freistellungsauftrag hier nicht, fehlen {missing}.",
    "v_short_covered": "Mit vollem Sparer-Pauschbetrag reicht es.",
    "v_unknown": "Guthaben {cash}: nicht prüfbar, nicht jeder Fonds ist modelliert.",
    "v_partial": "Die Summen enthalten die nicht modellierten Fonds nicht.",
    "v_upper": "In diesem Jahr übernommene Positionen zählen als ganzjährig gehalten, frühere "
    "Ausschüttungen sind unbekannt: obere Schätzung.",
    "v_debit": "Depot „{name}“: Vorabpauschale {year} erfasst: {amount} am {day} abgebucht.",
    "v_debit_none": "Depot „{name}“: Vorabpauschale {year} als ausgefallen markiert (0,00 €).",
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
    "w_vs": "Dein Depot vs. Alternativen seit {takeover} (nach Steuern bei Verkauf): beste "
    "{best}, schlechteste {worst}",
    "w_vs_one": "Dein Depot vs. Alternativen seit {takeover} (nach Steuern bei Verkauf): {best}",
    "w_vs_na": "Dein Depot vs. Alternativen: noch nicht verfügbar (wird berechnet, oder ein Kurs "
    "oder eine Steuerberechnung fehlt)",
    "w_tax_na": "Realisierte Gewinne, Steuern und Pauschbetrag: nicht verfügbar (Kurs fehlt "
    "oder Fall nicht modelliert)",
    "estimate": " (geschätzt)",
    "n_head": "Depot „{name}“: Dividenden und Kapitalmaßnahmen vom {day}",
    "n_dividend": "Dividende {name}",
    "n_dividend_expected": "Dividende {name}: erwartet, noch nicht bestätigt",
    "n_withholding_expected": "Ausländische Quellensteuer: {amount}",
    "n_expected_hint": "Gebucht wird erst, wenn du die Gutschrift des Brokers bestätigst.",
    "expected_dividend": "Erwartet, noch nicht bestätigt: Dividende {name} vom {day}: brutto "
    "{gross}, Quellensteuer {withholding}, netto {net}",
    "warn_dividend": "- Dividende {name} vom {day} (netto etwa {amount}) ist noch nicht "
    "bestätigt, seit {age} Handelstagen",
    "n_gross": "Brutto: {amount}",
    "n_withholding": "Ausländische Quellensteuer: {amount} (anrechenbar: {credit})",
    "n_withholding_na": "Ausländische Quellensteuer: {amount} (anrechenbarer Teil: nicht "
    "modelliert)",
    "n_taxes": "Kapitalertragsteuer {kapest}, Soli {soli}, Kirchensteuer {kist}{est}",
    "n_net": "Netto: {amount}",
    "n_allowance": "Sparer-Pauschbetrag dadurch genutzt: {used}; übrig {year}: {left}{est}",
    "n_allowance_na": "Sparer-Pauschbetrag: nicht verfügbar (Fall nicht modelliert)",
    "n_paid_out": "Ausgezahlt: {amount}",
    "n_reinvested": "Wieder angelegt: {amount}",
    "n_rule_below_minimum": "Regel: Netto unter dem Mindestbetrag von {minimum}, stattdessen "
    "ausgezahlt",
    "n_rule_minimum_reached": "Regel: Netto erreicht den Mindestbetrag von {minimum}, wieder "
    "angelegt",
    "n_split": "Aktiensplit {name}, Verhältnis {ratio}",
    "n_reverse_split": "Aktienzusammenlegung {name}, Verhältnis {ratio}",
    "n_spin_off": "Abspaltung von {name}: {ratio} neue Aktie(n) je Aktie, {share} der "
    "Anschaffungskosten gehen auf die neuen Aktien über",
    "n_stock_merger": "Aktientausch {name}: {ratio} neue Aktie(n) je Aktie",
    "n_cash_merger": "Barabfindung {name}",
    "n_delisting": "Delisting {name}",
    "n_cash": "Erhaltene Barzahlung: {amount}",
    "n_before": "Vorher:",
    "n_after": "Nachher:",
    "n_none": "- keine Stücke",
    "n_lot": "- {day}: {qty} Stück, Einstand {cost}",
    "n_lot_unknown": "- Kaufdatum unbekannt: {qty} Stück, Einstand {cost}",
    "n_lots_more": "- … und {n} weitere Lots",
    "n_new": "Neu: {name}, gebuchter Wert (Einstand):",
    "n_not_modelled": "Kapitalmaßnahme {action} bei {name}: nicht modelliert ({reason}), es "
    "wurde nichts gebucht.",
    "r_spin_off_data_incomplete": "Daten unvollständig",
    "r_stock_merger_data_incomplete": "Daten unvollständig",
    "r_currency_not_modelled": "Währung nicht modelliert",
    "r_instrument_type_not_modelled": "Wertpapierart nicht modelliert",
    "r_child_instrument_unknown": "neues Wertpapier unbekannt",
    "r_late_action_position_changed": "Bestand seit dem Ex-Tag verändert",
    "r_late_action_received_share_changed": "erhaltene Aktien seit dem Ex-Tag verändert",
    "r_other": "Grund im Entscheidungsprotokoll",
    "a_split": "Aktiensplit",
    "a_spin_off": "Abspaltung",
    "a_stock_merger": "Aktientausch",
    "a_cash_merger": "Barabfindung",
    "a_delisting": "Delisting",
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


def _qty(value: Decimal, lang: str) -> str:
    places = max(0, min(6, -value.normalize().as_tuple().exponent))  # type: ignore[operator]
    return _num(value, lang, places)


def _lots_lines(lots: list[LotView], m: dict[str, str], lang: str, limit: int = 6) -> list[str]:
    if not lots:
        return [m["n_none"]]
    lines = [
        (m["n_lot"] if x.acquired_on else m["n_lot_unknown"]).format(
            day=_day(x.acquired_on, lang) if x.acquired_on else "",
            qty=_qty(x.quantity, lang),
            cost=_eur(x.cost, lang),
        )
        for x in lots[:limit]
    ]
    if len(lots) > limit:
        lines.append(m["n_lots_more"].format(n=len(lots) - limit))
    return lines


def render_notice(n: Notice, lang: str = "de") -> str:
    """One booked dividend or corporate action (or a refused action) in money terms."""
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    if n.kind == "not_modelled":
        reason = m.get(f"r_{n.reason}", m["r_other"])
        return m["n_not_modelled"].format(
            action=m.get(f"a_{n.action}", n.action or ""), name=n.instrument, reason=reason
        )
    if n.kind == "dividend":
        assert n.gross is not None and n.withholding is not None and n.net is not None
        est = m["estimate"] if n.estimate else ""

        def e(v: Decimal | None) -> str:
            return _eur(v if v is not None else Decimal(0), lang)

        title = m["n_dividend_expected" if n.expected else "n_dividend"].format(name=n.instrument)
        lines = [title, m["n_gross"].format(amount=e(n.gross))]
        if n.creditable is None and not n.expected:
            lines.append(m["n_withholding_na"].format(amount=e(n.withholding)))
        elif n.expected:
            lines.append(m["n_withholding_expected"].format(amount=e(n.withholding)))
        else:
            lines.append(m["n_withholding"].format(amount=e(n.withholding), credit=e(n.creditable)))
        lines.append(
            m["n_taxes"].format(kapest=e(n.kapest), soli=e(n.soli), kist=e(n.church_tax), est=est)
        )
        lines.append(m["n_net"].format(amount=e(n.net)))
        if n.expected:
            lines.append(m["n_expected_hint"])
        elif n.allowance_used_by is None:
            lines.append(m["n_allowance_na"])
        else:
            lines.append(
                m["n_allowance"].format(
                    used=e(n.allowance_used_by), year=n.day.year, left=e(n.allowance_left), est=est
                )
            )
        if n.payout:
            lines.append(m["n_paid_out"].format(amount=e(n.payout)))
        if n.reinvested:
            lines.append(m["n_reinvested"].format(amount=e(n.reinvested)))
        if n.rule:
            lines.append(m[f"n_rule_{n.rule}"].format(minimum=e(n.minimum)))
        return "\n".join(lines)
    key = {"split": "n_split", "reverse_split": "n_reverse_split"}.get(n.kind, f"n_{n.kind}")
    share = _pct(n.cost_share, lang).replace("+", "") if n.cost_share is not None else ""
    lines = [m[key].format(name=n.instrument, ratio=n.ratio, share=share)]
    lines.append(m["n_before"])
    lines += _lots_lines(n.before, m, lang)
    lines.append(m["n_after"])
    lines += _lots_lines(n.after, m, lang)
    if n.new_instrument:
        lines.append(m["n_new"].format(name=n.new_instrument))
        lines += _lots_lines(n.new_lots, m, lang)
    if n.cash:
        lines.append(m["n_cash"].format(amount=_eur(n.cash, lang)))
    return "\n".join(lines)


def render_notice_blocks(name: str, notices: list[Notice], lang: str = "de") -> list[str]:
    """One block per depot and day; a day too long for one message is split by notice."""
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    blocks: list[str] = []
    for day in sorted({n.day for n in notices}):
        head = m["n_head"].format(name=name, day=_day(day, lang))
        parts = [render_notice(n, lang) for n in notices if n.day == day]
        whole = "\n\n".join([head, *parts])
        if len(whole) <= TELEGRAM_LIMIT - 200:
            blocks.append(whole)
        else:
            blocks += [f"{head}\n\n{p}" for p in parts]
    return blocks


def render_depot(s: DepotSummary, lang: str = "de") -> str:
    """The block of one depot (summary lines only, no footer)."""
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    kind = m["kind_real" if s.kind == "real" else "kind_simulation"]
    if s.day is None:
        return m["depot"].format(name=s.name, kind=kind, day="–")
    lines = [m["depot"].format(name=s.name, kind=kind, day=_day(s.day, lang))]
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
    lines += [
        m["expected"].format(name=x.name, amount=_eur(x.amount, lang), day=_day(x.due, lang))
        for x in s.expected_savings
    ]
    lines += [
        m["expected_dividend"].format(
            name=x.name, day=_day(x.due, lang), gross=_eur(x.gross, lang),
            withholding=_eur(x.withholding, lang), net=_eur(x.net, lang),
        )
        for x in s.expected_dividends
    ]  # fmt: skip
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
    v = s.vs_alternatives
    if v is not None:
        lines.append(_vs_line(v, m, lang))
    if s.stale:
        items = "; ".join(m["stale_item"].format(name=x.name, day=_day(x.bar_date, lang),
                                                 age=x.age_days) for x in s.stale)  # fmt: skip
        lines.append(m["stale"].format(items=items))
    return "\n".join(lines)


def _vs_line(v: VsAlternatives, m: dict[str, str], lang: str) -> str:
    """ "Dein Depot vs. Alternativen": best and worst alternative, EUR difference to the depot."""
    if v.best is None or v.worst is None:
        return m["w_vs_na"]

    def one(x: AlternativeDiff) -> str:
        return f"{short_name(x.alternative, lang)} {_eur(x.difference, lang, True)}"

    takeover = _day(v.takeover, lang)
    if v.best.alternative == v.worst.alternative:
        return m["w_vs_one"].format(takeover=takeover, best=one(v.best))
    return m["w_vs"].format(takeover=takeover, best=one(v.best), worst=one(v.worst))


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
    without a valued day in that week or archived is left out (nothing to report)."""
    monday = target - timedelta(days=target.weekday())
    sim = _simulator(engine, data_dir)
    out = []
    for i in (i for i in active_ids(engine) if wanted is None or i in wanted):
        s = depot_summary(engine, MarketStore(data_dir), sim, i, target)
        if s.day is not None and s.day >= monday:
            out.append(with_alternatives(engine, data_dir, s))
    return out


def with_alternatives(engine: Engine, data_dir: Path, s: DepotSummary) -> DepotSummary:
    """Add "Dein Depot vs. Alternativen" to the summary of a real depot that has shadows."""
    if s.kind == "real":
        from foliosimlab.api.alternatives import digest_line

        s.vs_alternatives = digest_line(engine, data_dir, s.portfolio_id)
    return s


# -- data warnings -----------------------------------------------------------------------------
@dataclass
class PriceWarning:
    instrument_id: str
    name: str
    kind: str  # "stale" | "manual" | "no_price"
    bar_date: date | None = None
    age: int = 0  # stale: trading days; manual: calendar days


@dataclass
class DepotWarnings:
    portfolio_id: str
    name: str
    prices: list[PriceWarning] = field(default_factory=list)
    # Savings-plan instalments of a real depot still unconfirmed after ``OVERDUE_DAYS`` (#381).
    overdue: list[Expectation] = field(default_factory=list)
    overdue_names: dict[str, str] = field(default_factory=dict)  # instrument id -> name
    today: date = date.min
    # Expected dividends of a real depot still unconfirmed after their longer grace (#401).
    overdue_dividends: list[DividendExpectation] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.prices or self.overdue or self.overdue_dividends)


def trading_days_between(start: date, end: date) -> int:
    """Weekdays in ``(start, end]`` (no exchange calendar: holidays count as trading days)."""
    n, d = 0, start
    while d < end:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


def depot_warnings(
    engine: Engine, data_dir: Path, portfolio_id: str, today: date, stale_days: int
) -> DepotWarnings:
    """Held instruments of the depot whose last close is older than ``stale_days`` trading days
    on ``today``, whose latest price is a manual one, or that have no close at all."""
    sim = _simulator(engine, data_dir)
    ledger = sim.ledger
    cfg = sim.config(portfolio_id)
    out = DepotWarnings(portfolio_id, ledger.get_portfolio(portfolio_id).name)
    state = LedgerState.replay(
        portfolio_id,
        ledger.events(portfolio_id),
        ledger.get_portfolio(portfolio_id).allow_negative_cash,
    )
    master, store = InstrumentMaster(engine), MarketStore(data_dir).cached()
    out.today = today
    out.overdue = expectations.overdue(engine, portfolio_id, today)
    out.overdue_dividends = dividend_expected.overdue(engine, portfolio_id, today)
    late = [e.instrument_id for e in out.overdue]
    for iid in (*late, *(d.instrument_id for d in out.overdue_dividends)):
        found = InstrumentMaster(engine).get(iid)
        out.overdue_names[iid] = found.name if found else iid
    for iid, qty in sorted(state.positions().items()):
        if qty <= 0:
            continue
        inst = master.get(iid)
        name = inst.name if inst else iid
        r = price_at(store, cfg, iid, today, _ANY_AGE)
        if r.close is None:
            out.prices.append(PriceWarning(iid, name, "no_price"))
        elif r.provider == MANUAL:
            since = r.bar_date or (cfg.start_date if cfg.locked().get(iid) else None)
            age = (today - since).days if since else 0
            out.prices.append(PriceWarning(iid, name, "manual", r.bar_date or since, age))
        elif r.bar_date is not None:
            age = trading_days_between(r.bar_date, today)
            if age > stale_days:
                out.prices.append(PriceWarning(iid, name, "stale", r.bar_date, age))
    return out


def render_warnings(w: DepotWarnings, lang: str = "de") -> str:
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    lines = [m["warn_head"].format(name=w.name)]
    for p in w.prices:
        if p.kind == "no_price":
            lines.append(m["warn_no_price"].format(name=p.name))
        elif p.kind == "manual" and p.bar_date is None:
            lines.append(m["warn_manual_undated"].format(name=p.name))
        else:
            key = "warn_manual" if p.kind == "manual" else "warn_stale"
            assert p.bar_date is not None
            lines.append(m[key].format(name=p.name, day=_day(p.bar_date, lang), age=p.age))
    for e in w.overdue:
        lines.append(
            m["warn_expected"].format(
                name=w.overdue_names.get(e.instrument_id, e.instrument_id),
                day=_day(e.due, lang),
                amount=_eur(e.amount, lang),
                age=trading_days_between(e.due, w.today),
            )
        )
    lines += [
        m["warn_dividend"].format(
            name=w.overdue_names.get(d.instrument_id, d.instrument_id), day=_day(d.due, lang),
            amount=_eur(d.net, lang), age=trading_days_between(d.due, w.today),
        )
        for d in w.overdue_dividends
    ]  # fmt: skip
    return "\n".join(lines)


def render_vorab(name: str, item: vorab.Item, lang: str = "de") -> str:
    """The forecast (or still expected debit) of one year, one line per fund."""
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    lines = [m["v_head"].format(name=name, year=item.year, next=item.year + 1)]
    for f in item.funds:
        if f.reason:
            lines.append(m["v_fund_na"].format(name=f.name, reason=m[f"v_reason_{f.reason}"]))
        elif f.vorabpauschale and f.tax is not None:
            lines.append(
                m["v_fund"].format(
                    name=f.name, vorab=_eur(f.vorabpauschale, lang), tax=_eur(f.tax, lang)
                )
            )
    assert item.cash is not None
    if item.tax_allowance is not None and item.tax_no_allowance is not None:
        lines.append(
            m["v_sum_allowance"].format(next=item.year + 1, amount=_eur(item.tax_allowance, lang))
        )
        lines.append(m["v_sum_none"].format(amount=_eur(item.tax_no_allowance, lang)))
    cash = _eur(item.cash, lang)
    if item.cash_check == "short":
        assert item.missing is not None
        lines.append(m["v_short"].format(cash=cash, missing=_eur(item.missing, lang)))
        if item.covered_with_allowance:
            lines.append(m["v_short_covered"])
    elif item.cash_check in ("covered", "unknown"):
        lines.append(m[f"v_{item.cash_check}"].format(cash=cash))
    if not item.complete:
        lines.append(m["v_partial"])
    if item.upper_estimate:
        lines.append(m["v_upper"])
    return "\n".join(lines)


VORAB_SENT = "vorabpauschale_notified"  # setting: keys of the messages already sent
VORAB_MESSAGE_FROM = 24  # of December: the last week of the year


def vorab_messages(
    engine: Engine, data_dir: Path, settings: NotificationSettings, today: date, lang: str
) -> list[tuple[str, str]]:
    """Unsent Vorabpauschale messages as (dedup key, text): the estimate from 24 December until
    the debit is recorded, then one with the booked amount. Nothing without a fund whose
    Vorabpauschale is above 0 or not modelled (#404)."""
    if "new_decision" not in settings.events:
        return []
    with engine.connect() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key=:k"), {"k": VORAB_SENT}).scalar()
    sent = set(json.loads(row)) if row else set()
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    names = depot_names(engine)
    store = MarketStore(data_dir)
    out: list[tuple[str, str]] = []
    for pid in active_ids(engine):
        if (settings.depots is not None and pid not in settings.depots) or (
            kind_of(engine, pid) != "real"
        ):
            continue
        try:
            name = names.get(pid, pid)
            for year, (amount, day) in vorab.recorded(engine, pid, today.year - 1).items():
                key = f"{pid}:{year}:debit:{amount}"
                if key not in sent:
                    text_key = "v_debit" if amount else "v_debit_none"
                    message = m[text_key].format(
                        name=name, year=year, amount=_eur(amount, lang), day=_day(day, lang)
                    )
                    out.append((key, message))
            for item in vorab.status(engine, store, pid, today):
                key = f"{pid}:{item.year}:estimate"
                if (
                    item.state in ("forecast", "expected")
                    and (item.vorabpauschale > 0 or not item.complete)
                    and today >= date(item.year, 12, VORAB_MESSAGE_FROM)
                    and key not in sent
                ):
                    out.append((key, render_vorab(name, item, lang)))
        except Exception:  # one depot must not silence the others
            log.warning("vorabpauschale message failed for a depot", exc_info=True)
    return out


TAX_YEAR_SENT = "tax_year_notified"  # setting: keys of the messages already sent


def tax_year_messages(
    engine: Engine, data_dir: Path, settings: NotificationSettings, today: date, lang: str
) -> list[tuple[str, str]]:
    """Unsent messages of the new year as (dedup key, text), in January at the first run that
    finds them due (#405): the report of the closed year and, while the Freistellungsauftrag of
    the new one is not confirmed, the reminder. Each once per depot and year."""
    if "new_decision" not in settings.events or today.month != 1:
        return []
    with engine.connect() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key=:k"), {"k": TAX_YEAR_SENT})
        sent = set(json.loads(row.scalar() or "[]"))
    names = depot_names(engine)
    store = MarketStore(data_dir)
    sim = _simulator(engine, data_dir)
    out: list[tuple[str, str]] = []
    year = today.year - 1
    for pid in active_ids(engine):
        if settings.depots is not None and pid not in settings.depots:
            continue
        try:
            keys = (f"{pid}:{year}:report", f"{pid}:{today.year}:reminder")
            if all(k in sent for k in keys) or not tax_year.available(sim, pid, year, today):
                continue
            report = tax_year.build(engine, store, pid, year, today)
            assert report is not None
            if keys[0] not in sent:
                out.append((keys[0], tax_year_text.message(report, lang)))
            if keys[1] not in sent and tax_year.needs_reminder(sim, pid, today):
                new = tax_year.new_year(sim, pid, today, report)
                body = tax_year_text.reminder(names.get(pid, pid), new, lang)
                out.append((keys[1], body))
        except Exception:  # one depot must not silence the others
            log.warning("tax year message failed for a depot", exc_info=True)
    return out


def mark_sent(engine: Engine, setting: str, key: str) -> None:
    with engine.begin() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key=:k"), {"k": setting}).scalar()
        keys = sorted({*(json.loads(row) if row else []), key})
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": setting, "v": json.dumps(keys)},
        )


def is_quiet(s: DepotSummary, quiet_pct: Decimal, has_warning: bool, has_event: bool) -> bool:
    """A depot with a known day change below the threshold, no warning and no event."""
    if has_warning or has_event or s.value is None or s.change_pct is None:
        return False
    return abs(s.change_pct * 100) < quiet_pct


LATE_ROOM = 100  # characters kept free for the "delivered late" line


def pack(
    blocks: list[outbox.Block], footer: str, limit: int = TELEGRAM_LIMIT
) -> list[list[outbox.Block]]:
    """Group blocks (separated by an empty line) into messages of at most ``limit`` characters,
    leaving room for the footer. A single block longer than the limit is cut."""
    room = limit - len(footer) - 2
    groups: list[list[outbox.Block]] = []
    size = 0
    for block in blocks:
        block = {**block, "text": block["text"][:room]}
        if groups and size + 2 + len(block["text"]) <= room:
            groups[-1].append(block)
            size += 2 + len(block["text"])
        else:
            groups.append([block])
            size = len(block["text"])
    return groups


def chunk(blocks: list[str], footer: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """``pack`` of plain texts; the last message ends with the footer."""
    groups = pack([{"key": None, "text": b} for b in blocks], footer, limit)
    parts = ["\n\n".join(b["text"] for b in g) for g in groups]
    if parts:
        parts[-1] = f"{parts[-1]}\n\n{footer}"
    return parts


def _percent(value: str, lang: str) -> str:
    text_ = f"{Decimal(value) * 100:.1f}"
    return (text_ if lang == "en" else text_.replace(".", ",")) + " %"


def _concentration_message(payload: dict[str, Any], depot: str, lang: str) -> str:
    """Telegram text of a concentration proposal (#378); estimates, never advice."""
    en = lang == "en"
    weight, limit = _percent(payload["weight"], lang), _percent(payload["threshold"], lang)
    if en:
        lines = [
            f'Open concentration proposal for "{depot}"',
            f"Trigger: {payload['name']} is {weight} of the depot (threshold {limit}).",
        ]
    else:
        lines = [
            f"Offener Konzentrationsvorschlag für Depot „{depot}“",
            f"Anlass: {payload['name']} macht {weight} des Depots aus (Schwelle {limit}).",
        ]
    redirect = payload.get("redirect")
    if redirect and redirect.get("moves"):
        lines.append(
            "Recommendation: redirect savings plans (no sale, no tax):"
            if en
            else "Empfehlung: Sparpläne umlenken (kein Verkauf, keine Steuer):"
        )
        unit = "month" if en else "Monat"
        for m in redirect["moves"]:
            old, new = _eur(Decimal(m["old_amount"]), lang), _eur(Decimal(m["new_amount"]), lang)
            lines.append(f"- {m['name']}: {old} → {new} / {unit}")
        months = redirect.get("months_after")
        if months is None:
            lines.append(
                "Threshold not reached at current amounts."
                if en
                else "Schwelle wird mit den aktuellen Beträgen nicht erreicht."
            )
        else:
            lines.append(
                f"Below the threshold in about {months} months at current amounts."
                if en
                else f"Unter der Schwelle in etwa {months} Monaten bei aktuellen Beträgen."
            )
    else:
        lines.append(
            "No savings plan can be redirected." if en else "Kein Sparplan kann umgelenkt werden."
        )
    sale = payload.get("sale") or {}
    if sale.get("status") == "not_modelled":
        lines.append(
            "Second option, sale: not modelled."
            if en
            else "Zweite Option, Verkauf: nicht modelliert."
        )
    elif sale:
        fee, tax = _eur(Decimal(sale["fee"]), lang), _eur(Decimal(sale["tax"]), lang)
        lines.append(
            f"Second option, sale: {sale['quantity']} {sale['name']}, fee {fee}, "
            f"estimated tax {tax}."
            if en
            else f"Zweite Option, Verkauf: {sale['quantity']} {sale['name']}, Gebühr {fee}, "
            f"geschätzte Steuer {tax}."
        )
    lines.append(
        "Alternative: do nothing. Simulation, not investment advice."
        if en
        else "Alternative: Nichts tun. Simulation, keine Anlageberatung."
    )
    return "\n".join(lines)


def _market_watch_message(kind: str, payload: dict[str, Any], depot: str, lang: str) -> str:
    """Telegram text of a crisis review or opportunity proposal (#379); estimates, never advice."""
    en = lang == "en"
    name = payload["name"]
    if kind == "crisis_proposal":
        depth = _percent(payload["drawdown"], lang)
        level = "Review" if en else "Prüfen"  # a single holding goes no higher (#403)
        lines = [
            f'Open crisis review for "{depot}"'
            if en
            else f"Offene Krisenprüfung für Depot „{depot}“",
            f"Trigger: {name} is {depth} below its peak (level {level})."
            if en
            else f"Anlass: {name} liegt {depth} unter dem Höchststand (Stufe {level}).",
        ]
        history = payload.get("history") or []
        if history:
            worst = history[0]
            lines.append(
                f"Comparable earlier fall: {_percent(worst['depth'], lang)}, recovered after "
                f"{worst['months_to_recover']} months."
                if en
                else f"Vergleichbarer früherer Rückgang: {_percent(worst['depth'], lang)}, "
                f"erholt nach {worst['months_to_recover']} Monaten."
            )
        sale = payload.get("sale") or {}
        if sale.get("status") == "not_modelled":
            lines.append("Selling now: not modelled." if en else "Verkauf jetzt: nicht modelliert.")
        elif sale:
            fee, tax = _eur(Decimal(sale["fee"]), lang), _eur(Decimal(sale["tax"]), lang)
            lines.append(
                f"Selling now: fee {fee}, estimated tax {tax}."
                if en
                else f"Verkauf jetzt: Gebühr {fee}, geschätzte Steuer {tax}."
            )
    else:
        lines = [
            f'Open top-up proposal for "{depot}"'
            if en
            else f"Offener Nachkaufvorschlag für Depot „{depot}“",
            f"Trigger: {name} is {_percent(payload['below_high'], lang)} below its 52-week high, "
            f"{_percent(payload['below_mean'], lang)} below its 200-day mean."
            if en
            else f"Anlass: {name} liegt {_percent(payload['below_high'], lang)} unter dem "
            f"52-Wochen-Hoch, {_percent(payload['below_mean'], lang)} unter dem 200-Tage-Mittel.",
        ]
        amount = _eur(Decimal(payload["amount"]), lang)
        single, plan = (
            _eur(Decimal(payload["fee_single"]), lang),
            _eur(Decimal(payload["fee_plan"]), lang),
        )
        lines.append(
            f"One-off top-up of {amount}: fee {single} as single order vs. {plan} in the plan."
            if en
            else f"Einmalige Aufstockung um {amount}: Gebühr {single} als Einzelorder "
            f"statt {plan} im Sparplan."
        )
    lines.append(
        "Alternative: do nothing first. Simulation, not investment advice."
        if en
        else "Alternative: zuerst Nichts tun. Simulation, keine Anlageberatung."
    )
    return "\n".join(lines)


def build_messages(
    events: list[str],
    detail: dict[str, Any],
    summaries: list[DepotSummary],
    lang: str = "de",
    warnings: list[DepotWarnings] | None = None,
    names: dict[str, str] | None = None,
    notices: dict[str, list[Notice]] | None = None,
) -> list[str]:
    """``build_blocks`` packed into messages; empty when nothing is to report."""
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    found = build_blocks(events, detail, summaries, lang, warnings, names, notices)
    return chunk([b["text"] for b in found], m["footer"])


def build_blocks(
    events: list[str],
    detail: dict[str, Any],
    summaries: list[DepotSummary],
    lang: str = "de",
    warnings: list[DepotWarnings] | None = None,
    names: dict[str, str] | None = None,
    notices: dict[str, list[Notice]] | None = None,
) -> list[outbox.Block]:
    """Blocks (German or English) for the selected events, keyed for the outbox.

    ``summaries``: the depots to describe, already restricted to those that advanced and are not
    quiet. ``warnings``: data warnings per depot; ``names``: depot names by portfolio id;
    ``notices``: booked dividends and corporate actions per portfolio id.
    """
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    portfolios = detail.get("portfolios", [])
    blocks: list[outbox.Block] = []

    def add(body: str, key: str | None = None, about: list[str] | None = None) -> None:
        blocks.append({"key": key, "text": body} | ({"about": about} if about else {}))

    if "daily_summary" in events:
        for s in summaries:
            add(render_depot(s, lang), f"summary:{s.portfolio_id}")
    if DCA in events:
        for pid, items in (notices or {}).items():
            for body in render_notice_blocks((names or {}).get(pid, pid), items, lang):
                add(body)
    n = int(detail.get("decisions", 0))
    if "new_decision" in events and n:
        add(m["decisions"].format(n=n))
    if "new_decision" in events:
        for proposal in detail.get("advisory_proposals", []):
            payload = proposal["payload"]
            name = (names or {}).get(proposal["portfolio_id"], proposal["portfolio_id"])
            if proposal.get("kind") in ("crisis_proposal", "opportunity_proposal"):
                add(_market_watch_message(proposal["kind"], payload, name, lang))
                continue
            if proposal.get("kind") == "concentration_proposal":
                add(_concentration_message(payload, name, lang))
                continue
            if lang == "en":
                lines = [
                    f'Open year-end proposal for "{name}"',
                    "Trigger: unused annual saver's allowance.",
                ]
            else:
                lines = [
                    f"Offener Jahresendvorschlag für Depot „{name}“",
                    "Anlass: noch nicht genutzter Sparer-Pauschbetrag.",
                ]
            for sale in payload["sales"]:
                lots = ", ".join(f"{lot['id']}: {lot['quantity']}" for lot in sale["lots"])
                if lang == "en":
                    lines.append(
                        f"Sell and rebuy {sale['quantity']} {sale['name']} (lots {lots}); "
                        f"gain {_eur(Decimal(sale['gain']), lang)}, "
                        f"order fees {_eur(Decimal(sale['sell_fee']), lang)} + "
                        f"{_eur(Decimal(sale['buy_fee']), lang)}, estimated later tax saved "
                        f"{_eur(Decimal(sale['later_tax_saved']), lang)}."
                    )
                else:
                    lines.append(
                        f"{sale['quantity']} {sale['name']} verkaufen und zurückkaufen "
                        f"(Lose {lots}); Gewinn {_eur(Decimal(sale['gain']), lang)}, "
                        f"Ordergebühren {_eur(Decimal(sale['sell_fee']), lang)} + "
                        f"{_eur(Decimal(sale['buy_fee']), lang)}, später geschätzt "
                        f"{_eur(Decimal(sale['later_tax_saved']), lang)} Steuern gespart."
                    )
            lines.append(
                "Estimates; loss pots are offset first. Alternative: do nothing."
                if lang == "en"
                else "Steuerwerte geschätzt; Verlusttöpfe werden zuerst verrechnet "
                "(§ 20 Abs. 6 EStG). Alternative: Nichts tun."
            )
            add("\n".join(lines))
    if "data_problem" in events:
        # What an unreachable provider causes is the "outage" notice, ``about`` its subjects
        # ("*": no price at all), so that only news is sent. Everything else stays apart.
        unreachable = set(detail.get("unreachable") or ())
        errors = detail.get("data_errors", [])
        waiting = [
            e
            for e in errors
            if e["subject"] in unreachable
            or (unreachable and e.get("message_key") == "scheduler.no_price_refreshed")
        ]
        failed = [p for p in portfolios if p["status"] == "failed"]
        refresh = detail.get("refresh") or {}
        for found, key, about in (
            (waiting, outbox.OUTAGE, sorted({e["subject"] for e in waiting})),
            ([e for e in errors if e not in waiting], "problem:errors", None),
        ):
            if found:
                subjects = ", ".join(sorted({e["subject"] for e in found}))
                add(m["data_errors"].format(n=len(found), subjects=subjects), key, about)
        if refresh.get("held") and not refresh.get("refreshed"):
            if unreachable:
                add(m["no_refresh"], outbox.OUTAGE, ["*"])
            else:
                add(m["no_refresh"], "problem:refresh")
        for p in failed:
            reason = (
                stop_text(p["message_key"], p["params"], lang)
                if "message_key" in p
                else m["failed_generic"]
            )
            name = (names or {}).get(p["portfolio_id"], p["portfolio_id"])
            add(m["failed_depot"].format(name=name, reason=reason), f"failed:{p['portfolio_id']}")
        for w in warnings or []:
            if w:
                add(render_warnings(w, lang), f"warn:{w.portfolio_id}")
    return blocks


def _simulator(engine: Engine, data_dir: Path) -> Simulator:
    return Simulator(LedgerService(engine), MarketStore(data_dir), engine)


def depot_names(engine: Engine) -> dict[str, str]:
    with engine.connect() as c:
        return {
            r[0]: r[1]
            for r in c.execute(
                text(
                    "SELECT p.id, p.name FROM portfolio p "
                    "JOIN sim_portfolio s ON s.portfolio_id=p.id "
                    "WHERE p.archived=0 AND p.id NOT IN (SELECT shadow_id FROM portfolio_shadow) "
                    "ORDER BY p.created_at, p.id"
                )
            )
        }


def summaries_for(
    engine: Engine, data_dir: Path, only: list[str] | None = None, wanted: list[str] | None = None
) -> list[DepotSummary]:
    """Summaries of the portfolios in ``wanted`` (default: all) and, if given, in ``only``."""
    sim = _simulator(engine, data_dir)
    ids = active_ids(engine)
    ids = [i for i in ids if (wanted is None or i in wanted) and (only is None or i in only)]
    return [depot_summary(engine, MarketStore(data_dir), sim, i) for i in ids]


def advanced(detail: dict[str, Any]) -> list[str]:
    """Portfolios the run advanced by at least one trading day."""
    return [
        p["portfolio_id"]
        for p in detail.get("portfolios", [])
        if p["status"] == "ok" and p.get("days", 0) > 0
    ]


def advanced_ok(detail: dict[str, Any]) -> list[str]:
    """Portfolios the run advanced without a failure."""
    return [p["portfolio_id"] for p in detail.get("portfolios", []) if p["status"] == "ok"]


def _warnings_for(
    engine: Engine, data_dir: Path, settings: NotificationSettings, today: date
) -> list[DepotWarnings]:
    ids = active_ids(engine)
    return [
        depot_warnings(engine, data_dir, i, today, settings.stale_days)
        for i in ids
        if settings.depots is None or i in settings.depots
    ]


def notices_for(
    engine: Engine,
    data_dir: Path,
    settings: NotificationSettings,
    detail: dict[str, Any] | None = None,
    today: date | None = None,
    window_days: int = 30,
) -> dict[str, list[Notice]]:
    """Booked dividends and corporate actions of the real depots, by portfolio id.

    With ``detail`` (a scheduler run): what that run booked (ledger sequence above the one before
    the run, refused actions after the last day before it). Without: the last ``window_days``
    days up to ``today`` (preview). Only depots the user marked as real, and chosen ones.
    """
    if DCA not in settings.events:
        return {}
    out: dict[str, list[Notice]] = {}
    for pid in active_ids(engine):
        if (settings.depots is not None and pid not in settings.depots) or (
            kind_of(engine, pid) != "real"
        ):
            continue
        if detail is None:
            found = recent(engine, data_dir, pid, window_days, today)
        else:
            item = next((p for p in detail.get("portfolios", []) if p["portfolio_id"] == pid), None)
            if item is None or item.get("status") != "ok" or "seq_before" not in item:
                continue
            before = item.get("day_before")
            found = collect(
                engine, data_dir, pid, since_sequence=item["seq_before"],
                after_day=date.fromisoformat(before) if before else None,
            )  # fmt: skip
        if found:
            out[pid] = found
    return out


def preview(
    engine: Engine, data_dir: Path, kind: str = "daily", today: date | None = None
) -> dict[str, Any]:
    """The message as it would be built from the current data (all selected depots, whether or
    not they advanced today): ``text`` (the messages joined), ``messages``, ``summaries``,
    ``warnings`` and ``quiet`` (depots a quiet day would leave out of the daily message)."""
    s, lang = load_settings(engine), get_language(engine)
    today = today or date.today()
    summaries = summaries_for(engine, data_dir, wanted=s.depots)
    warnings = _warnings_for(engine, data_dir, s, today) if "data_problem" in s.events else []
    flagged = {w.portfolio_id for w in warnings if w}
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    notices = notices_for(engine, data_dir, s, today=today) if kind != "weekly" else {}
    if kind == "weekly":  # as of each depot's last day
        blocks = [render_weekly(with_alternatives(engine, data_dir, x), lang) for x in summaries]
    else:
        blocks = [render_depot(x, lang) for x in summaries]
        blocks += [render_warnings(w, lang) for w in warnings if w]
        names = depot_names(engine)
        for pid, items in notices.items():
            blocks += render_notice_blocks(names.get(pid, pid), items, lang)
        blocks += [body for _, body in vorab_messages(engine, data_dir, s, today, lang)]
        blocks += [body for _, body in tax_year_messages(engine, data_dir, s, today, lang)]
    messages = chunk(blocks, m["footer"])
    if not messages:
        messages = [f"{m['nothing']}\n\n{m['footer']}"]
    return {
        "text": "\n\n".join(messages),
        "messages": messages,
        "summaries": [x.to_dict() for x in summaries],
        "warnings": [asdict(w) for w in warnings if w],
        "notices": {pid: [x.to_dict() for x in items] for pid, items in notices.items()},
        "quiet": [
            x.portfolio_id
            for x in summaries
            if is_quiet(x, s.quiet_pct, x.portfolio_id in flagged, False)
        ],
    }


def _enqueue(
    state: dict[str, Any],
    run_id: int | None,
    run_day: str,
    blocks: list[outbox.Block],
    footer: str,
) -> None:
    group = uuid.uuid4().hex
    for part in pack(blocks, footer, TELEGRAM_LIMIT - LATE_ROOM):
        state["entries"].append(
            {"run": run_id, "group": group, "day": run_day, "late": False, "footer": footer,
             "blocks": part}
        )  # fmt: skip


def _deliver(
    engine: Engine,
    notifier: TelegramNotifier,
    state: dict[str, Any],
    now: datetime,
    background: bool,
) -> tuple[int, NotificationError | None]:
    if now.isoformat() < state.get("not_before", ""):  # Telegram asked us to wait (HTTP 429)
        wait = NotificationError("notifications.rate_limited", 429)
        return 0, wait if state["entries"] and not background else None
    lang = get_language(engine)
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE

    def render(entry: dict[str, Any], blocks: list[outbox.Block], last: bool) -> str:
        parts = [b["text"] for b in blocks]
        if entry["late"]:
            parts.insert(0, m["late"].format(day=_day(date.fromisoformat(entry["day"]), lang)))
        if last:
            parts.append(entry["footer"])
        return "\n\n".join(parts)

    sent, error = outbox.deliver(
        engine,
        state,
        notifier.send,
        render,
        NotificationError,
        now,
        background,
        lambda setting, key: mark_sent(engine, setting, key),
    )
    assert error is None or isinstance(error, NotificationError)
    return sent, error


def deliver_pending(
    engine: Engine,
    data_dir: Path,
    transport: Transport = urllib_transport,
    now: datetime | None = None,
) -> None:
    """Between runs: send what is still in the outbox, if Telegram answers by now."""
    with outbox.LOCK:
        if not load_settings(engine).enabled:
            return
        notifier = make_notifier(engine, data_dir, transport)
        if notifier is not None:
            state = outbox.load(engine)
            _deliver(engine, notifier, state, now or datetime.now(), background=True)


def notify_run(
    engine: Engine,
    data_dir: Path,
    detail: dict[str, Any],
    status: str,
    run_day: str,
    transport: Transport = urllib_transport,
    now: datetime | None = None,
    run_id: int | None = None,
    trigger: str | None = None,
) -> dict[str, Any]:
    """Queue and send the message of one scheduler run. Never raises; the outcome is returned so
    the run history (and with it the data status) can show it: ``sent`` | ``skipped`` |
    ``failed`` (then what was not delivered stays in the outbox)."""
    with outbox.LOCK:
        try:
            if not load_settings(engine).enabled:
                outbox.clear(engine)
                return {"status": "skipped"}
            notifier = make_notifier(engine, data_dir, transport)
            if notifier is None:
                return {"status": "skipped"}
            now = now or datetime.now()
            state = outbox.load(engine)
            broken = False
            try:
                _collect(engine, data_dir, state, detail, run_day, run_id, trigger)
            except Exception:  # what is queued already still goes out
                log.warning("telegram notification failed: notifications.error")
                broken = True
            outbox.save(engine, state)
            sent, error = _deliver(engine, notifier, state, now, background=False)
            if error is not None:
                return {
                    "status": "failed",
                    "message_key": error.key,
                    "http_status": error.status,
                    "pending": len(state["entries"]),
                }
            if broken:
                return {"status": "failed", "message_key": "notifications.error",
                        "http_status": None}  # fmt: skip
            return {"status": "sent" if sent else "skipped"}
        except Exception:  # never block the run; no exception text (could carry the token)
            log.warning("telegram notification failed: notifications.error")
            return {"status": "failed", "message_key": "notifications.error", "http_status": None}


def _collect(
    engine: Engine,
    data_dir: Path,
    state: dict[str, Any],
    detail: dict[str, Any],
    run_day: str,
    run_id: int | None,
    trigger: str | None,
) -> None:
    """Put this run's blocks into the outbox and drop what they replace."""
    settings = load_settings(engine)
    today = date.fromisoformat(run_day)
    if "refresh" in detail:  # only a run that asked the providers knows about the outage
        state["hold_outage"] = bool(detail.get("retry_pending"))
        still = set(detail.get("unreachable") or ())
        if not still:
            outbox.drop(engine, state, lambda key: key == outbox.OUTAGE)
        elif not detail["refresh"]["refreshed"]:
            still.add("*")
        # What is reachable again is news when it fails the next time.
        state["reported"] = sorted(still & set(state.get("reported", ())))
        recovered = {f"failed:{p}" for p in advanced_ok(detail)}
        outbox.drop(engine, state, lambda key: key in recovered)
    warnings = (
        _warnings_for(engine, data_dir, settings, today)
        if "data_problem" in settings.events
        else []
    )
    flagged = {w.portfolio_id for w in warnings if w}
    has_event = "new_decision" in settings.events and int(detail.get("decisions", 0)) > 0
    notices = notices_for(engine, data_dir, settings, detail)
    # A summary of today still waiting is built again, so the newest figures go out.
    waiting = {
        b["key"].removeprefix("summary:")
        for e, b in outbox.blocks(state)
        if "refresh" in detail and e["day"] == run_day and (b["key"] or "").startswith("summary:")
    }
    summaries = (
        [
            x
            for x in summaries_for(
                engine,
                data_dir,
                only=[*advanced(detail), *waiting],
                wanted=settings.depots,
            )
            if x.portfolio_id in waiting
            or not is_quiet(
                x,
                settings.quiet_pct,
                x.portfolio_id in flagged,
                has_event or x.portfolio_id in notices,
            )
        ]
        if "daily_summary" in settings.events
        else []
    )
    lang = get_language(engine)
    if settings.depots is not None:  # failed advances only for the depots the user chose
        detail = {
            **detail,
            "portfolios": [
                p for p in detail.get("portfolios", []) if p["portfolio_id"] in settings.depots
            ],
            "advisory_proposals": [
                p
                for p in detail.get("advisory_proposals", [])
                if p["portfolio_id"] in settings.depots
            ],
        }
    found = build_blocks(
        settings.events, detail, summaries, lang, warnings, depot_names(engine), notices
    )
    reported = set(state.get("reported", ()))
    found = [
        b for b in found if not (b["key"] == outbox.OUTAGE and set(b.get("about", ())) <= reported)
    ]
    old = state.get("sent_today", {})
    if trigger == "retry" and old.get("day") == run_day:  # a retry repeats no problem
        found = [b for b in found if b["text"] not in old["texts"]]
    replaced = {b["key"] for b in found if b["key"]}
    outbox.drop(
        engine,
        state,
        lambda key: key in replaced or ("data_problem" in settings.events and key[:5] == "warn:"),
    )
    m = _EN_MESSAGE if lang == "en" else _DE_MESSAGE
    _enqueue(state, run_id, run_day, found, m["footer"])

    queued = {b["key"] for _, b in outbox.blocks(state)}
    for setting, messages, footer in (
        (VORAB_SENT, vorab_messages, m["footer"]),
        (TAX_YEAR_SENT, tax_year_messages, tax_year_text.labels(lang)["footer"]),
    ):
        for key, body in messages(engine, data_dir, settings, today, lang):
            if f"{setting}:{key}" not in queued:
                block = {"key": f"{setting}:{key}", "text": body, "mark": [setting, key]}
                _enqueue(state, run_id, run_day, [block], footer)
    # Not from figures of an outage: the digest waits until the retries are through.
    target = None if detail.get("retry_pending") else weekly_due(settings, today)
    if target is not None:
        weekly = [
            {"key": f"weekly:{x.portfolio_id}", "text": render_weekly(x, lang)}
            for x in weekly_summaries(engine, data_dir, target, settings.depots)
        ]
        keys = {b["key"] for b in weekly}
        outbox.drop(engine, state, lambda key: key in keys)
        _enqueue(state, run_id, run_day, weekly, m["footer"])
        outbox.save(engine, state)  # queued before it is marked as done for the week
        settings.weekly_last = week_key(target)  # also when no depot had a day this week
        save_settings(engine, settings)
