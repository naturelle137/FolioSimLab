"""Natural-language explanations of recorded decisions; numbers are never invented.

A *fact sheet* (stable ids such as ``payload.inputs.total``) is built from the immutable
decision record and the ledger events it caused. The deterministic **template**
explanation (German or English, per the UI language) is always available. If an LLM is ready
it may phrase the explanation as JSON sentences that each cite fact ids; the text is accepted
only if every number, date and instrument in a sentence occurs in the facts that sentence
cites (number format of the language, see :func:`validate_sentences`). Any violation discards
the LLM text, the template is shown and the reason is recorded. Results are cached immutably
per decision + model + prompt version; the decision record is never altered. Not investment advice.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.app.ledger_service import encode_event
from foliosimlab.core.events import LedgerEvent, TaxPaid, TaxRefund
from foliosimlab.decisions.records import DecisionRecord
from foliosimlab.llm.port import LlmError, LlmProvider

# 2: instrument ids stay unformatted (#219); 3: no internal fields (#222);
# 4: opaque fact aliases, no sequence numbers in the prompt (#345)
PROMPT_VERSION = 4
TEMPLATE = "template"

_DATE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?([Ee][+-]?\d+)?$")  # str(Decimal) may use E-8
# Payload and event fields whose value (or list items) is an instrument id.
_INSTRUMENT_KEYS = {
    "instrument_id", "instrument", "child_instrument_id", "new_instrument_id",
    "core", "sell", "buy", "benchmark", "held",
}  # fmt: skip
# Internal references and versions: never facts (the header states the configuration version).
_SKIP = {
    "data_refs",
    "data_ref",
    "strategy_decision",
    "strategy_version",
    "withdrawal",
    "key",
    "after_close",  # replay detail of a late booking
    "month",  # instalment month of a savings plan; not a date the validator could check
}

# German labels (default language; ``_EN`` below; message keys stay in ``key``).
LABELS = {
    "amount": "Betrag", "instrument_id": "Instrument", "instrument": "Instrument",
    "child_instrument_id": "Abgespaltenes Instrument", "new_instrument_id": "Neues Instrument",
    "settlement_price": "Abrechnungskurs",
    "ratio": "Verhältnis (neue je alte Aktie)", "cost_share": "Anteil der Anschaffungskosten",
    "cash_per_share": "Barzahlung je Aktie", "fraction_price": "Kurs für Bruchstücke",
    "numerator": "Neue Aktien", "denominator": "Je alte Aktien",
    "withholding": "Quellensteuer", "net": "Netto",
    "quantity": "Menge", "price": "Kurs", "fee": "Gebühr", "value": "Wert",
    "side": "Seite", "excess": "Überhang", "advantage": "Vorteil", "hurdle": "Hürde",
    "action": "Aktion", "total": "Gesamtwert", "cash": "Zahlungsmittel", "gross": "Brutto",
    "net_after_tax": "Netto nach Steuern", "level": "Stufe", "previous_level": "Vorherige Stufe",
    "chosen": "Gewählt", "reason_key": "Grund", "sell": "Verkauf", "buy": "Kauf",
    "weight": "Gewicht", "target": "Ziel", "as_of": "Stichtag", "benchmark": "Benchmark",
    "benchmark_as_of": "Benchmark-Stichtag", "savings_today": "Heutige Sparrate",
    "total_value": "Gesamtwert", "weights": "Gewicht", "scores": "Bewertung",
    "excluded": "Ausgeschlossen", "held": "Gehalten", "rationale": "Begründung",
    "core": "Kerninstrument", "holdings": "Anzahl Satelliten",
    "min_advantage": "Mindestvorteil", "mode": "Modus", "unavailable": "Nicht messbar",
    "portfolio_drawdown": "Rückgang Depot", "benchmark_drawdown": "Rückgang Benchmark",
    "benchmark_volatility": "Schwankung Benchmark",
    "observe": "Schwelle Beobachten", "review": "Schwelle Prüfen", "act": "Schwelle Handeln",
    "paid": "Ausgezahlt", "cash_before": "Zahlungsmittel vorher", "fees": "Gebühren",
    "tax": "Steuer", "base": "Bezugswert", "rate": "Jahressatz in Prozent",
    "indexation": "Anpassung in Prozent je Jahr", "year": "Jahr", "payout": "Auszahlung",
    "reinvest": "Wiederanlage", "execution": "Ausführung",
    "rule": "Angewandte Regel", "reinvest_min_amount": "Mindestbetrag für die Wiederanlage",
    "savings_plan_id": "Sparplan Nr.",
    "ex_date": "Ex-Tag", "booking": "Buchung", "price_date": "Kursdatum",
    "acquired_before": "Nur Bestand mit Kauf vor dem", "per_unit": "Ausschüttung je Anteil",
    "vorab_year": "In der Vorabpauschale berücksichtigt für",
    "cost": "Anschaffungskosten", "acquired_on": "Kaufdatum",
    "tradable": "Handelbar",
    "lots": "Beträge je Kauf", "start_price": "Kurs am Jahresanfang",
    "end_price": "Kurs am Jahresende", "start_price_day": "Datum des Anfangskurses",
    "reverses": "Storniert Buchung Nr.", "reason": "Grund",
    "unadjusted_dividends": "Ohne diesen Split gebuchte Dividenden (Ex-Tage)",
    "received_share_dividends": "Ohne diese Anteile gebuchte Dividenden des erhaltenen "
    "Anteils (Ex-Tage)",
}  # fmt: skip
KINDS = {
    "strategy": "Strategieentscheidung", "proposal": "Vorschlag", "dividend": "Dividende",
    "dividend_reinvest": "Wiederanlage", 
    "savings_plan": "Sparplan-Ausführung",
    "crisis": "Krisenregel", "spin_off": "Abspaltung",
    "delisting": "Delisting", "cash_merger": "Barabfindung", "stock_merger": "Aktientausch",
    "withdrawal": "Entnahme", "withdrawal_sale": "Verkauf zur Entnahme",
    "withdrawal_base": "Bezugswert der Entnahme", "split": "Aktiensplit",
    "tax_shortfall": "Nachschuss für die Steuer",
    "broker_booking": "Buchung aus dem Depot",
    "opening": "Übernahme aus Bestandsdepot",
}  # fmt: skip
OUTCOMES = {
    "hold": "Halten", "decided": "Entschieden", "executed": "Ausgeführt", "rejected": "Abgelehnt",
    "expected": "Erwartet",
    "observe": "Beobachten", "review": "Prüfen", "act": "Handeln", "resolved": "Beendet",
    "skipped": "Übersprungen",
}  # fmt: skip
EVENTS = {
    "TransferIn": "Depotübernahme",
    "Buy": "Kauf", "Sell": "Verkauf", "Fee": "Gebühr", "DividendPaid": "Dividende",
    "TaxPaid": "Steuer gezahlt", "TaxRefund": "Steuer erstattet", "Deposit": "Einzahlung",
    "Withdrawal": "Auszahlung", "Split": "Aktiensplit",
    "SpinOff": "Abspaltung", "StockMerger": "Aktientausch",
    "CashMerger": "Barabfindung", "Delisting": "Delisting", "InterestPaid": "Zinsen",
    "Vorabpauschale": "Vorabpauschale",
    "Reversal": "Stornierung",
    "PositionCorrection": "Bestandskorrektur",
}  # fmt: skip
SIDES = {"buy": "Kauf", "sell": "Verkauf", "hold": "Halten"}
RATIONALES = {
    "strategy.hold.no_price": "Kein Kurs verfügbar; Position halten.",
    "strategy.hold.not_tradable": "Instrument nicht handelbar; Position halten.",
    "strategy.passive.invest_cashflow": "Verfügbares Kapital passiv investieren.",
    "strategy.switch.day_one": "Alle Positionen verkaufen und in die Zielanlage umschichten.",
    "strategy.rebalance.threshold": "Abweichung über der Schwelle: Positionen an die Zielgewichte "
    "angleichen.",
    "strategy.core_satellite.hold": "Positionen halten.",
    "strategy.core_satellite.invest": "Zahlungsmittel gemäß Zielgewichten investieren.",
    "strategy.core_satellite.rebalance": "Positionen an Zielgewichte annähern.",
    "strategy.hybrid.hold": "Positionen halten.",
    "strategy.hybrid.invest": "Kapital gemäß Bewertung investieren.",
    "strategy.hybrid.switch": "Positionen aufgrund höherer Bewertung wechseln.",
    "tax.rationale.vorabpauschale_shortfall": "Das Cash deckte die Steuer auf die "
    "Vorabpauschale nicht; der fehlende Betrag wurde eingezahlt.",
    "crisis.rationale.observe": "Beobachten: Schwelle erreicht, nur protokolliert.",
    "crisis.rationale.review": "Prüfen: höhere Schwelle erreicht, kein Handel.",
    "crisis.rationale.act": "Handeln: höchste Schwelle erreicht, die Regel der Strategie "
    "wird angewendet.",
    "crisis.rationale.resolved": "Alle Messwerte wieder unter den Schwellen.",
    "crisis.rationale.skipped": "Keine Messung möglich, weil Daten fehlen.",
    "withdrawal.rationale.withdrawal_from_cash": "Die Entnahme wurde aus vorhandenem Cash bezahlt.",
    "withdrawal.rationale.withdrawal_sold_to_fund": "Anteile wurden anteilig zum Marktwert "
    "verkauft, sodass nach Gebühren und Steuern die Entnahme gedeckt ist.",
    "withdrawal.rationale.withdrawal_shortfall": "Das Depot deckt die Entnahme nicht; alles "
    "wurde verkauft und der Rest entnommen.",
}  # fmt: skip
REASONS = {
    "vorabpauschale_shortfall": "Cash reichte nicht für die Steuer auf die Vorabpauschale",
    "no_price_today": "Heute kein Kurs verfügbar",
    "taxable_sell_avoided": "Steuerpflichtiger Verkauf vermieden",
    "advantage_below_hurdle": "Vorteil unterhalb der Hürde",
    "crisis_pause": "Kauf pausiert (Krisenregel)",
    "not_tradable": "Position als nicht handelbar markiert",
    "reversal_blocked": "Geschätzte Dividende bleibt gebucht: wieder angelegte Stücke sind "
    "bereits verkauft",
    "crisis_data_missing": "Daten für die Krisenregeln fehlen",
    "crisis_disabled": "Krisenregeln deaktiviert",
    "price_stale": "Kurs veraltet", "price_missing": "Kurs fehlt",
    "insufficient_cash": "Zahlungsmittel reichen nicht",
    "not_held": "Alternative hält das Wertpapier nicht",
    "amount_too_small": "Betrag zu klein für eine Order",
    "guardrail_max_position_weight": "Leitplanke: Obergrenze je Position überschritten",
    "guardrail_max_stock_weight": "Leitplanke: Obergrenze je Einzelaktie überschritten",
    "guardrail_no_short": "Leitplanke: keine Leerverkäufe",
    "guardrail_min_cash": "Leitplanke: Mindest-Cash unterschritten",
    "guardrail_max_stock_allocation": "Leitplanke: Obergrenze für Einzelaktien überschritten",
    "guardrail_max_turnover": "Leitplanke: monatliches Umschlagslimit überschritten",
    "counterfactual_skipped": "Im Gegenfaktisch übersprungen",
    "instrument_not_in_universe": "Instrument nicht im Anlageuniversum",
    "currency_not_modelled": "Währung nicht modelliert",
    "invalid_order": "Ungültige Order",
    "spin_off_data_incomplete": "Daten zur Abspaltung unvollständig",
    "child_instrument_unknown": "Abgespaltenes Instrument unbekannt",
    "stock_merger_data_incomplete": "Daten zum Aktientausch unvollständig",
    "new_instrument_unknown": "Neues Instrument unbekannt",
    "instrument_type_not_modelled": "Instrumenttyp nicht modelliert",
    "withdrawal_from_cash": "Entnahme aus vorhandenem Cash",
    "withdrawal_sold_to_fund": "Entnahme durch Verkäufe finanziert (nach Gebühren und Steuern)",
    "withdrawal_shortfall": "Depot reicht nicht: Rest entnommen, weitere Entnahmen entfallen",
    "withdrawal_gross_up_failed": "Verkaufsbetrag für die Entnahme nicht bestimmbar",
    "late_split_position_changed": "Split erst nach dem Ex-Tag bekannt: Bestand seither "
    "verkauft oder umgetauscht, nicht nachbuchbar",
    "late_action_position_changed": "Kapitalmaßnahme erst nach dem Ex-Tag bekannt: Bestand "
    "seither verändert, nicht nachbuchbar",
    "late_action_received_share_changed": "Kapitalmaßnahme erst nach dem Ex-Tag bekannt: Der "
    "erhaltene Anteil wurde seither durch Split oder andere Kapitalmaßnahme verändert, nicht "
    "nachbuchbar",
}  # fmt: skip
STRATEGIES = {
    "passive": "Passiv", "core_satellite": "Kern und Satelliten", "hybrid": "Hybrid",
    "target_weights": "Zielgewicht", "switch": "Umschichtung", "rebalance": "Rebalancing",
}  # fmt: skip
# Enumerated payload values by field name.
_LEVELS = {"none": "Keine", "observe": "Beobachten", "review": "Prüfen", "act": "Handeln"}
VALUES = {
    "level": _LEVELS,
    "previous_level": _LEVELS,
    "action": {
        "buy": "Kauf", "sell": "Verkauf", "switch": "Wechsel", "rebalance": "Umschichten",
        "pause_buys": "Käufe pausieren",
    },
    "booking": {"late": "Nachträglich (Ex-Tag bereits simuliert)"},
    "mode": {
        "fixed": "Fester Betrag", "indexed": "Fester Betrag mit Anpassung",
        "percent": "Anteil am Depotwert", "payout": "Auszahlen", "reinvest": "Wiederanlegen",
        "split": "Aufteilen", "cashflow": "Nur mit Zuflüssen", "band": "Mit Toleranzband",
    },
    "execution": {"savings_plan": "Sparplan", "order": "Einzelorder"},
    "rule": {
        "below_minimum": "Netto unter dem Mindestbetrag: ausgezahlt",
        "minimum_reached": "Netto erreicht den Mindestbetrag: wieder angelegt",
    },
    "excluded": {"insufficient_history": "Kurshistorie zu kurz", "stale_data": "Kurs veraltet"},
    "unavailable": {
        "portfolio_drawdown": "Rückgang Depot", "benchmark_drawdown": "Rückgang Benchmark",
        "benchmark_volatility": "Schwankung Benchmark",
    },
}  # fmt: skip
# Free-text rationales of orders and proposals (``strategy.*`` keys are in ``RATIONALES``).
ORDER_RATIONALES = {
    "invest cashflow": "Zufluss investieren",
    "cashflow rebalancing": "Zufluss zum Ausgleich der Gewichte nutzen",
    "band rebalancing": "Toleranzband überschritten",
    "switch to higher score": "Wechsel zur höheren Bewertung",
    "dividend reinvestment": "Dividende wieder anlegen",
    "crisis rebalance": "Umschichtung durch die Krisenregel",
    "savings plan": "Sparplan ausführen",
    "switch to target": "Umschichtung in die Zielanlage",
    "rebalance to target": "Auf die Zielgewichte zurückführen",
}
# Upper-case tokens that are not instruments.
SAFE_TOKENS = {"EUR", "USD", "ETF", "TWR", "XIRR", "ISIN", "KI", "FIFO", "GBP", "CHF"}
DISCLAIMER = "Simulation und Erklärung aus gespeicherten Fakten, keine Anlageberatung."

# Fact labels, headings and sentence templates of the sheet, German (default) and English.
# Names that are not listed fall back to the German tables above.
_DE_TEXT = {
    "day": "Tag", "kind": "Typ", "outcome": "Ergebnis", "strategy": "Strategie",
    "config_version": "Konfigurationsversion", "reason": "Grund", "rationale": "Begründung",
    "bar_date": "Kursdatum",
    "header": "Am {day} wurde ein Eintrag vom Typ „{kind}“ mit dem Ergebnis „{outcome}“ erfasst "
    "(Konfigurationsversion {version}).",
    "rationale_line": "Begründung: {text}", "reason_line": "Grund: {text}",
    "no_alt": "Es wurden keine Alternativen erwogen.",
    "inputs": "Eingaben der Strategie", "order": "Betroffene Order",
    "alternatives": "Erwogene Alternativen", "proposals": "Vorschläge der Strategie",
    "snapshot": "Datengrundlage", "effects": "Buchungen und Steuerwirkung",
    "disclaimer": DISCLAIMER,
    "prompt": (
        "Erkläre auf Deutsch in wenigen sachlichen Sätzen, warum diese Simulationsentscheidung "
        "so ausgefallen ist. Nutze ausschließlich die folgenden Fakten (id | Bezeichnung | Wert). "
        "Jeder Satz nennt in `facts` die ids aller Fakten, auf die er sich stützt (auch für jedes "
        "genannte Datum, Instrument und jede Zahl). Zahlen, Daten "
        "und Instrumente müssen genau so (deutsche Schreibweise) in den genannten Fakten stehen; "
        "erfinde nichts, rechne nichts, gib keine Empfehlung. Antworte als JSON "
        '{{"sentences": [{{"text": "...", "facts": ["id"]}}]}}.\n\n'
    ),
}  # fmt: skip
_EN_TEXT = {
    "day": "Day", "kind": "Type", "outcome": "Outcome", "strategy": "Strategy",
    "config_version": "Configuration version", "reason": "Reason", "rationale": "Rationale",
    "bar_date": "Price date",
    "header": "On {day} an entry of type “{kind}” with the outcome “{outcome}” was recorded "
    "(configuration version {version}).",
    "rationale_line": "Rationale: {text}", "reason_line": "Reason: {text}",
    "no_alt": "No alternatives were considered.",
    "inputs": "Strategy inputs", "order": "Affected order",
    "alternatives": "Alternatives considered", "proposals": "Strategy proposals",
    "snapshot": "Data basis", "effects": "Postings and tax effect",
    "disclaimer": "Simulation and explanation from stored facts, not investment advice.",
    "prompt": (
        "Explain in English, in a few factual sentences, why this simulation decision turned "
        "out as it did. Use only the following facts (id | label | value). Each sentence lists "
        "in `facts` the ids of all facts it relies on (also for every date, instrument and "
        "number it mentions). Numbers, dates and instruments must "
        "appear exactly like this (English notation) in the cited facts; invent nothing, "
        "calculate nothing, give no recommendation. Answer as JSON "
        '{{"sentences": [{{"text": "...", "facts": ["id"]}}]}}.\n\n'
    ),
}  # fmt: skip
_EN = {
    "LABELS": {
        "amount": "Amount", "instrument_id": "Instrument", "instrument": "Instrument",
        "child_instrument_id": "Spun-off instrument", "new_instrument_id": "New instrument",
        "settlement_price": "Settlement price",
        "ratio": "Ratio (new per old share)", "cost_share": "Share of acquisition cost",
        "cash_per_share": "Cash per share", "fraction_price": "Price for fractional shares",
        "numerator": "New shares", "denominator": "Per old shares",
        "withholding": "Withholding tax", "net": "Net",
        "quantity": "Quantity", "price": "Price", "fee": "Fee", "value": "Value",
        "side": "Side", "excess": "Excess", "advantage": "Advantage", "hurdle": "Hurdle",
        "action": "Action", "total": "Total value", "cash": "Cash", "gross": "Gross",
        "net_after_tax": "Net after tax", "level": "Level", "previous_level": "Previous level",
        "chosen": "Chosen", "reason_key": "Reason", "sell": "Sell", "buy": "Buy",
        "weight": "Weight", "target": "Target", "as_of": "As of", "benchmark": "Benchmark",
        "benchmark_as_of": "Benchmark as of", "savings_today": "Savings contribution today",
        "total_value": "Total value", "weights": "Weight", "scores": "Score",
        "excluded": "Excluded", "held": "Held", "rationale": "Rationale",
        "core": "Core instrument", "holdings": "Number of satellites",
        "min_advantage": "Minimum advantage", "mode": "Mode", "unavailable": "Not measurable",
        "portfolio_drawdown": "Portfolio drawdown", "benchmark_drawdown": "Benchmark drawdown",
        "benchmark_volatility": "Benchmark volatility",
        "observe": "Observe threshold", "review": "Review threshold", "act": "Act threshold",
        "paid": "Paid out", "cash_before": "Cash before", "fees": "Fees", "tax": "Tax",
        "base": "Base value", "rate": "Annual rate in percent",
        "indexation": "Yearly indexation in percent", "year": "Year", "payout": "Payout",
        "reinvest": "Reinvested", "execution": "Execution",
        "rule": "Rule applied", "reinvest_min_amount": "Minimum amount for reinvestment",
        "savings_plan_id": "Savings plan no.",
        "ex_date": "Ex-date", "booking": "Booking", "price_date": "Price date",
        "acquired_before": "Only shares bought before", "per_unit": "Distribution per unit",
        "vorab_year": "Counted in the Vorabpauschale of",
        "cost": "Acquisition cost", "acquired_on": "Acquired on",
        "tradable": "Tradable",
        "lots": "Amounts per purchase",
        "start_price": "Price at the start of the year",
        "end_price": "Price at the end of the year", "start_price_day": "Date of the start price",
        "reverses": "Reverses booking no.", "reason": "Reason",
        "unadjusted_dividends": "Dividends booked without this split (ex-dates)",
        "received_share_dividends": "Dividends of the received share booked without these "
        "shares (ex-dates)",
    },
    "KINDS": {
        "strategy": "Strategy decision", "proposal": "Proposal", "dividend": "Dividend",
        "dividend_reinvest": "Reinvestment", 
        "savings_plan": "Savings-plan execution",
        "crisis": "Crisis rule", "spin_off": "Spin-off",
        "withdrawal": "Withdrawal", "withdrawal_sale": "Sale to fund a withdrawal",
        "withdrawal_base": "Withdrawal base value",
        "delisting": "Delisting", "cash_merger": "Cash merger", "stock_merger": "Stock merger",
        "split": "Stock split", "opening": "Taken over from existing depot",
        "tax_shortfall": "Payment to cover tax",
        "broker_booking": "Booking of the depot",
    },
    "OUTCOMES": {
        "hold": "Hold", "decided": "Decided", "executed": "Executed", "rejected": "Rejected",
        "expected": "Expected",
        "observe": "Observe", "review": "Review", "act": "Act", "resolved": "Resolved",
        "skipped": "Skipped",
    },
    "EVENTS": {
        "TransferIn": "Transfer in",
        "Buy": "Buy", "Sell": "Sell", "Fee": "Fee", "DividendPaid": "Dividend",
        "TaxPaid": "Tax paid", "TaxRefund": "Tax refunded", "Deposit": "Deposit",
        "Withdrawal": "Withdrawal", "Split": "Stock split",
        "SpinOff": "Spin-off", "StockMerger": "Stock merger",
        "CashMerger": "Cash merger", "Delisting": "Delisting", "InterestPaid": "Interest",
        "Vorabpauschale": "Advance lump sum",
        "Reversal": "Reversal",
        "PositionCorrection": "Position correction",
    },
    "SIDES": {"buy": "Buy", "sell": "Sell", "hold": "Hold"},
    "RATIONALES": {
        "strategy.hold.no_price": "No price available; hold the position.",
        "strategy.hold.not_tradable": "Instrument not tradable; hold the position.",
        "strategy.passive.invest_cashflow": "Invest the available capital passively.",
        "strategy.switch.day_one": "Sell all positions and switch into the target holding.",
        "strategy.rebalance.threshold": "Deviation above the threshold: move positions to the "
        "target weights.",
        "strategy.core_satellite.hold": "Hold positions.",
        "strategy.core_satellite.invest": "Invest cash according to the target weights.",
        "strategy.core_satellite.rebalance": "Move positions towards the target weights.",
        "strategy.hybrid.hold": "Hold positions.",
        "strategy.hybrid.invest": "Invest capital according to the valuation.",
        "strategy.hybrid.switch": "Switch positions because of a higher valuation.",
        "tax.rationale.vorabpauschale_shortfall": "Cash did not cover the tax on the advance "
        "lump sum; the missing amount was paid in.",
        "crisis.rationale.observe": "Observe: threshold reached, logged only.",
        "crisis.rationale.review": "Review: higher threshold reached, no trade.",
        "crisis.rationale.act": "Act: highest threshold reached, the strategy's rule is applied.",
        "crisis.rationale.resolved": "All measures are below the thresholds again.",
        "withdrawal.rationale.withdrawal_from_cash": "The withdrawal was paid from existing cash.",
        "withdrawal.rationale.withdrawal_sold_to_fund": "Holdings were sold pro rata to market "
        "value so that the withdrawal is covered after fees and tax.",
        "withdrawal.rationale.withdrawal_shortfall": "The portfolio cannot cover the withdrawal; "
        "everything was sold and the remainder withdrawn.",
        "crisis.rationale.skipped": "No measurement possible because data is missing.",
    },
    "REASONS": {
        "amount_too_small": "Amount too small for an order",
        "guardrail_max_position_weight": "Guardrail: position limit exceeded",
        "guardrail_max_stock_weight": "Guardrail: single-stock limit exceeded",
        "vorabpauschale_shortfall": "Cash did not cover the tax on the advance lump sum",
        "no_price_today": "No price available today",
        "taxable_sell_avoided": "Taxable sale avoided",
        "advantage_below_hurdle": "Advantage below the hurdle",
        "crisis_pause": "Buying paused (crisis rule)",
        "not_tradable": "Position marked as not tradable",
        "reversal_blocked": "Estimated dividend stays booked: the reinvested units "
        "were sold since",
        "crisis_data_missing": "Data for the crisis rules is missing",
        "crisis_disabled": "Crisis rules disabled",
        "price_stale": "Price stale", "price_missing": "Price missing",
        "insufficient_cash": "Insufficient cash",
        "not_held": "Alternative does not hold the security",
        "guardrail_no_short": "Guardrail: no short selling",
        "guardrail_min_cash": "Guardrail: minimum cash undercut",
        "guardrail_max_stock_allocation": "Guardrail: single-stock cap exceeded",
        "guardrail_max_turnover": "Guardrail: monthly turnover limit exceeded",
        "counterfactual_skipped": "Skipped in the counterfactual",
        "instrument_not_in_universe": "Instrument not in the investment universe",
        "currency_not_modelled": "Currency not modelled",
        "invalid_order": "Invalid order",
        "spin_off_data_incomplete": "Spin-off data incomplete",
        "child_instrument_unknown": "Spun-off instrument unknown",
        "stock_merger_data_incomplete": "Stock merger data incomplete",
        "new_instrument_unknown": "New instrument unknown",
        "instrument_type_not_modelled": "Instrument type not modelled",
        "withdrawal_from_cash": "Withdrawal paid from existing cash",
        "withdrawal_sold_to_fund": "Withdrawal funded by sales (after fees and tax)",
        "withdrawal_shortfall": "Portfolio too small: remainder withdrawn, later ones skipped",
        "withdrawal_gross_up_failed": "Sale amount for the withdrawal could not be determined",
        "late_split_position_changed": "Split known only after its ex-date: shares sold or "
        "exchanged since, cannot be booked",
        "late_action_position_changed": "Corporate action known only after its ex-date: "
        "position changed since, cannot be booked",
        "late_action_received_share_changed": "Corporate action known only after its ex-date: "
        "the received share has since been changed by a split or another corporate action, "
        "cannot be booked",
    },
    "STRATEGIES": {
        "passive": "Passive", "core_satellite": "Core and satellites", "hybrid": "Hybrid",
        "target_weights": "Target weight", "switch": "Switch", "rebalance": "Rebalancing",
    },
    "ORDER_RATIONALES": {
        "invest cashflow": "Invest the cash flow",
        "cashflow rebalancing": "Use the cash flow to rebalance",
        "band rebalancing": "Tolerance band exceeded",
        "switch to higher score": "Switch to the higher score",
        "dividend reinvestment": "Reinvest the dividend",
        "crisis rebalance": "Rebalancing by the crisis rule",
        "savings plan": "Execute the savings plan",
        "switch to target": "Switch into the target holding",
        "rebalance to target": "Move back to the target weights",
    },
}  # fmt: skip
_VALUES_EN = {
    "level": (levels := {"none": "None", "observe": "Observe", "review": "Review",
                         "act": "Act"}),
    "previous_level": levels,
    "action": {
        "buy": "Buy", "sell": "Sell", "switch": "Switch", "rebalance": "Rebalance",
        "pause_buys": "Pause buying",
    },
    "booking": {"late": "Late (ex-date already simulated)"},
    "mode": {
        "fixed": "Fixed amount", "indexed": "Fixed amount with indexation",
        "percent": "Share of portfolio value", "payout": "Pay out", "reinvest": "Reinvest",
        "split": "Split", "cashflow": "Cash flows only", "band": "With tolerance band",
    },
    "execution": {"savings_plan": "Savings plan", "order": "Single order"},
    "rule": {
        "below_minimum": "Net below the minimum amount: paid out",
        "minimum_reached": "Net reaches the minimum amount: reinvested",
    },
    "excluded": {
        "insufficient_history": "Price history too short", "stale_data": "Price stale",
    },
    "unavailable": {
        "portfolio_drawdown": "Portfolio drawdown",
        "benchmark_drawdown": "Benchmark drawdown",
        "benchmark_volatility": "Benchmark volatility",
    },
}  # fmt: skip
_TABLES = {"de": {"LABELS": LABELS, "KINDS": KINDS, "OUTCOMES": OUTCOMES, "EVENTS": EVENTS,
                  "SIDES": SIDES, "RATIONALES": RATIONALES, "REASONS": REASONS,
                  "STRATEGIES": STRATEGIES,
                  "ORDER_RATIONALES": ORDER_RATIONALES},
           "en": _EN}  # fmt: skip


def _tbl(name: str, lang: str) -> dict[str, str]:
    return _TABLES.get(lang, _TABLES["de"])[name]


def _values(field: str, lang: str) -> dict[str, str]:
    """Translations of one enumerated payload field (empty: no enumeration)."""
    return (_VALUES_EN if lang == "en" else VALUES).get(field, {})


def _txt(lang: str) -> dict[str, str]:
    return _EN_TEXT if lang == "en" else _DE_TEXT


def disclaimer(lang: str = "de") -> str:
    return _txt(lang)["disclaimer"]


@dataclass(frozen=True)
class Fact:
    id: str
    kind: str  # number | date | instrument | text
    value: str  # canonical (Decimal text, ISO date, instrument id, key)
    label: str
    display: str  # German formatting, as the sentences must show it
    instrument: str | None = None  # instrument the fact is about (sentences may name it)


@dataclass(frozen=True)
class Sentence:
    text: str
    facts: tuple[str, ...]
    key: str | None = None  # message key of the template sentence


@dataclass
class Explanation:
    decision_id: str
    seq: int
    source: str  # "template" | "llm:<model>"
    prompt_version: int
    sentences: list[Sentence]
    facts: list[Fact]
    fallback_reason: str | None = None
    violations: list[dict[str, str]] = field(default_factory=list)
    cached: bool = False
    lang: str = field(default="de", repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if k != "lang"} | {
            "disclaimer": disclaimer(self.lang)
        }


# -- formatting -------------------------------------------------------------------------


def de_number(value: str | Decimal, lang: str = "de") -> str:
    d = Decimal(value)
    exp = int(d.as_tuple().exponent)
    if exp < -2:  # drop padding zeros beyond cents (same value)
        d = d.normalize()
        if int(d.as_tuple().exponent) > -2:
            d = d.quantize(Decimal("0.01"))
    if lang == "en":
        return f"{d:,f}"
    return f"{d:,f}".replace(",", "\0").replace(".", ",").replace("\0", ".")


def de_date(d: date | str, lang: str = "de") -> str:
    """German ``dd.mm.yyyy``; English ISO ``yyyy-mm-dd`` (the validator accepts both)."""
    d = date.fromisoformat(d) if isinstance(d, str) else d
    if lang == "en":
        return d.isoformat()
    return f"{d.day:02d}.{d.month:02d}.{d.year}"


def _field(path: str) -> str:
    """Last field name of a fact path (list positions are not names)."""
    parts = [p for p in path.split(".") if not p.isdigit()]
    return parts[-1] if parts else path


def _label(path: str, lang: str = "de") -> str:
    leaf = _field(path)
    return _tbl("LABELS", lang).get(leaf, leaf.replace("_", " "))


# -- fact sheet -------------------------------------------------------------------------


def _translated(fid: str, field: str, value: str, lang: str) -> str:
    """Display text of a stored key or enumerated value; unknown values stay as they are."""
    if fid == "decision.kind":
        table = _tbl("KINDS", lang)
    elif fid == "decision.outcome":
        table = _tbl("OUTCOMES", lang)
    elif fid == "decision.strategy":
        table = _tbl("STRATEGIES", lang)
    elif fid == "decision.reason" or field == "reason_key":
        table = _tbl("REASONS", lang)
    elif fid == "payload.rationale.key" or field == "rationale":
        table = _tbl("RATIONALES", lang) | _tbl("ORDER_RATIONALES", lang)
    elif field == "side":
        table = _tbl("SIDES", lang)
    else:
        table = _values(field, lang)
    return table.get(value, value)


def _fact(
    fid: str,
    value: Any,
    label: str,
    instrument: str | None = None,
    lang: str = "de",
    key: str | None = None,
) -> Fact | None:
    """``key`` is the field the value belongs to, if the path does not end with it."""
    if value is None or value == "" or isinstance(value, bool | dict | list):
        return None
    s = value.isoformat() if isinstance(value, date) else str(value)
    field = key or _field(fid)
    # Before the date and number checks: an id may consist of digits only.
    if field in _INSTRUMENT_KEYS:
        return Fact(fid, "instrument", s, label, s, s)
    if _DATE_ISO.match(s):
        return Fact(fid, "date", s, label, de_date(s, lang), instrument)
    if isinstance(value, int | float | Decimal) or _NUMBER.match(s):
        # a calendar year takes no thousands separator
        shown = s if field == "year" else de_number(s, lang)
        return Fact(fid, "number", s, label, shown, instrument)
    return Fact(fid, "text", s, label, _translated(fid, field, s, lang), instrument)


def _flatten(
    prefix: str, value: Any, instruments: set[str], inst: str | None, out: list[Fact],
    lang: str = "de", key: str | None = None,
) -> None:  # fmt: skip
    """``key`` is the nearest dict key above ``value``; list items inherit it."""
    if isinstance(value, dict):
        for k in sorted(value):
            # the record's own rationale is added separately (key and params)
            if k in _SKIP or (prefix == "payload" and k == "rationale"):
                continue
            _flatten(
                f"{prefix}.{k}", value[k], instruments, k if k in instruments else inst, out, lang,
                k,
            )  # fmt: skip
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _flatten(f"{prefix}.{i}", v, instruments, inst, out, lang, key)
    else:
        if key is not None and key in instruments:
            # A value filed under an instrument id: name the map and keep the id unchanged.
            field: str | None = _field(prefix.removesuffix(f".{key}"))
            label = f"{_label(prefix.removesuffix(f'.{key}'), lang)} {key}"
        else:
            field, label = key, _label(prefix, lang)
        if (f := _fact(prefix, value, label, inst, lang, field)) is not None:
            out.append(f)


def build_fact_sheet(
    d: DecisionRecord, events: Iterable[LedgerEvent], instruments: set[str], lang: str = "de"
) -> list[Fact]:
    """Facts of one decision with stable ids; ``events`` are the ledger events it caused."""
    out: list[Fact] = []
    t = _txt(lang)

    def add(f: Fact | None) -> None:
        if f is not None:
            out.append(f)

    def fact(fid: str, value: Any, label: str, instrument: str | None = None) -> Fact | None:
        return _fact(fid, value, label, instrument, lang)

    add(fact("decision.day", d.day, t["day"]))
    add(fact("decision.kind", d.kind, t["kind"]))
    add(fact("decision.outcome", d.outcome, t["outcome"]))
    add(fact("decision.strategy", d.strategy_ref.split("@")[0], t["strategy"]))
    add(fact("decision.config_version", d.config_version, t["config_version"]))
    if d.reason_key:
        add(fact("decision.reason", d.reason_key, t["reason"]))
    rationale = d.payload.get("rationale")
    if isinstance(rationale, dict) and rationale.get("key"):
        add(fact("payload.rationale.key", rationale["key"], t["rationale"]))
        _flatten(
            "payload.rationale.params", rationale.get("params") or {}, instruments, None, out, lang
        )
    elif isinstance(rationale, str):
        add(fact("payload.rationale.key", rationale, t["rationale"]))
    _flatten("payload", d.payload, instruments, None, out, lang)
    # data snapshot: ``bar:<provider>:<instrument>:<date>`` references
    refs = dict(d.payload.get("data_refs") or {})
    if isinstance(d.payload.get("data_ref"), str):
        refs[str(d.payload.get("instrument_id", ""))] = d.payload["data_ref"]
    for iid, ref in sorted(refs.items()):
        parts = str(ref).split(":")
        if len(parts) == 4 and parts[0] == "bar" and _DATE_ISO.match(parts[3]):
            add(fact(f"snapshot.{iid}.bar_date", parts[3], t["bar_date"], iid))
    # ledger effects (orders, fees, dividends) and the tax they triggered
    caused = [e for e in events if e.decision_id == d.id]
    seqs = {f"{d.portfolio_id}:{e.sequence}" for e in caused}
    taxes = [e for e in events if isinstance(e, TaxPaid | TaxRefund) and e.causation_id in seqs]
    for e in [*caused, *taxes]:
        name = type(e).__name__
        for fld, raw in sorted(encode_event(e).items()):
            if isinstance(raw, dict) and "amount" in raw:
                raw = raw["amount"]
            if (
                isinstance(raw, Decimal | str | int)
                and not isinstance(raw, bool)
                and fld not in {"kind", "currency"}
            ):
                inst = str(raw) if fld in _INSTRUMENT_KEYS else None
                add(
                    fact(
                        f"effect.{e.sequence}.{name}.{fld}",
                        raw,
                        f"{_tbl('EVENTS', lang).get(name, name)} {_label(fld, lang)}",
                        inst,
                    )
                )
    return out


# -- template ---------------------------------------------------------------------------


def _ids(facts: dict[str, Fact], *wanted: str) -> tuple[str, ...]:
    return tuple(i for i in wanted if i in facts)


def template_sentences(d: DecisionRecord, sheet: list[Fact], lang: str = "de") -> list[Sentence]:
    """Deterministic explanation straight from the facts (German or English, with keys)."""
    f = {x.id: x for x in sheet}
    t = _txt(lang)
    out: list[Sentence] = []
    kind = _tbl("KINDS", lang).get(d.kind, d.kind)
    outcome = _tbl("OUTCOMES", lang).get(d.outcome, d.outcome)
    out.append(
        Sentence(
            t["header"].format(
                day=f["decision.day"].display,
                kind=kind,
                outcome=outcome,
                version=f["decision.config_version"].display,
            ),
            _ids(f, "decision.day", "decision.kind", "decision.outcome", "decision.config_version"),
            "explain.tpl.header",
        )  # fmt: skip
    )
    rat = f.get("payload.rationale.key")
    if rat is not None and rat.value in RATIONALES:  # free-text rationales are not shown
        out.append(
            Sentence(
                t["rationale_line"].format(text=_tbl("RATIONALES", lang).get(rat.value, rat.value)),
                (rat.id,),
                "explain.tpl.rationale",
            )  # fmt: skip
        )
    if d.reason_key:
        out.append(
            Sentence(
                t["reason_line"].format(text=_tbl("REASONS", lang).get(d.reason_key, d.reason_key)),
                _ids(f, "decision.reason"),
                "explain.tpl.reason",
            )  # fmt: skip
        )
    groups = (
        ("explain.tpl.inputs", t["inputs"], "payload.inputs."),
        ("explain.tpl.order", t["order"], "payload.", None),
        ("explain.tpl.alternatives", t["alternatives"], "payload.alternatives."),
        ("explain.tpl.proposals", t["proposals"], "payload.proposals."),
        ("explain.tpl.snapshot", t["snapshot"], "snapshot."),
        ("explain.tpl.effects", t["effects"], "effect."),
    )
    for key, title, prefix, *_ in groups:
        if prefix == "payload.":  # top-level scalar fields of an order / action record
            members = [
                x for x in sheet
                if x.id.startswith("payload.") and x.id.count(".") == 1 and x.id != "payload.chosen"
            ]  # fmt: skip
        else:
            members = [x for x in sheet if x.id.startswith(prefix)]
        if key == "explain.tpl.alternatives" and not members:
            out.append(Sentence(t["no_alt"], (), "explain.tpl.no_alt"))
            continue
        if members:
            body = "; ".join(f"{x.label}: {x.display.rstrip('.')}" for x in members)
            out.append(Sentence(f"{title}: {body}.", tuple(x.id for x in members), key))
    return out


# -- validation -------------------------------------------------------------------------

_MONTHS = [
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
]
_MONTHS_EN = [
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
]  # fmt: skip
_ISO = (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "ymd")
_DATE_RES = (
    (re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b"), "dmy"),
    _ISO,
    (re.compile(rf"\b(\d{{1,2}})\. ({'|'.join(_MONTHS)}) (\d{{4}})\b"), "dMy"),
)
_DATE_RES_EN = (
    _ISO,
    (re.compile(rf"\b(\d{{1,2}}) ({'|'.join(_MONTHS_EN)}) (\d{{4}})\b"), "dMyEn"),
)
_TOKEN = re.compile(r"(?<![\w.])[A-Z][A-Z0-9]*(?:[.\-][A-Z0-9]+)*(?![\w])")
_NUM = re.compile(r"\d+(?:\.\d{3})*(?:,\d+)?|\d+")
_NUM_EN = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|\d+")


def _dates(s: str, lang: str = "de") -> tuple[str, list[date | None]]:
    found: list[date | None] = []
    for rx, mode in _DATE_RES_EN if lang == "en" else _DATE_RES:

        def take(m: re.Match[str], mode: str = mode) -> str:
            try:
                g = m.groups()
                if mode == "dmy":
                    found.append(date(int(g[2]), int(g[1]), int(g[0])))
                elif mode == "ymd":
                    found.append(date(int(g[0]), int(g[1]), int(g[2])))
                elif mode == "dMyEn":
                    found.append(date(int(g[2]), _MONTHS_EN.index(g[1]) + 1, int(g[0])))
                else:
                    found.append(date(int(g[2]), _MONTHS.index(g[1]) + 1, int(g[0])))
            except ValueError:
                found.append(None)
            return " "

        s = rx.sub(take, s)
    return s, found


def _dec(s: str, lang: str = "de") -> Decimal | None:
    try:
        if lang == "en":
            return Decimal(s.replace(",", ""))
        return Decimal(s.replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def _mention(instrument_id: str) -> re.Pattern[str]:
    """The id on its own, not as part of a word or of a number like ``1.234`` or ``234,5``."""
    return re.compile(rf"(?<!\w)(?<!\d[.,]){re.escape(instrument_id)}(?!\w|[.,]\d)")


def validate_text(
    sentence: str, cited: list[Fact], known_instruments: set[str], lang: str = "de"
) -> list[dict[str, str]]:
    """Violations of one sentence against the facts it cites (empty list: valid).

    Numbers must equal a cited number (or ×100, a percentage of a cited fraction) after
    German-format parsing, dates must equal a cited date, instruments must be cited.
    """
    bad: list[dict[str, str]] = []
    rest, dates = _dates(sentence, lang)
    cited_dates = {x.value for x in cited if x.kind == "date"}
    for dt in dates:
        if dt is None or dt.isoformat() not in cited_dates:
            bad.append({"code": "date_not_in_facts", "text": "invalid" if dt is None else
                        de_date(dt, lang)})  # fmt: skip
    cited_inst = {x.instrument for x in cited if x.instrument} | {
        x.value for x in cited if x.kind == "instrument"
    }
    for tok in _TOKEN.findall(rest):
        if tok in cited_inst or tok in SAFE_TOKENS:
            continue
        if tok in known_instruments or len(tok) > 1:
            bad.append({"code": "instrument_not_in_facts", "text": tok})
    allowed: set[Decimal] = set()
    for x in cited:
        if x.kind == "number":
            v = Decimal(x.value)
            allowed |= {v, abs(v), v * 100, abs(v) * 100}
    for tok in known_instruments:  # lower-case, mixed-case or digit mentions of a known id
        # A cited number may coincide with a digits-only id.
        if tok in cited_inst or (tok.isdigit() and Decimal(tok) in allowed):
            continue
        mentioned = _mention(tok).search(rest)
        if mentioned and not any(b["text"] == tok for b in bad):
            bad.append({"code": "instrument_not_in_facts", "text": tok})
    for tok in sorted(cited_inst, key=len, reverse=True):  # digits in cited ids are not numbers
        if any(ch.isdigit() for ch in tok):
            rest = _mention(tok).sub(" ", rest)
    rest = _TOKEN.sub(" ", rest)
    for m in (_NUM_EN if lang == "en" else _NUM).findall(rest):
        parsed = _dec(m, lang)
        if parsed is None or parsed not in allowed:
            bad.append({"code": "number_not_in_facts", "text": m})
    return bad


def validate_sentences(
    items: list[dict[str, Any]], sheet: list[Fact], known_instruments: set[str], lang: str = "de"
) -> list[dict[str, str]]:
    by_id = {f.id: f for f in sheet}
    bad: list[dict[str, str]] = []
    if not items:
        return [{"code": "empty", "text": ""}]
    for it in items:
        ids = it.get("facts") or []
        text_ = it.get("text")
        if not isinstance(text_, str) or not text_.strip():
            bad.append({"code": "empty", "text": ""})
            continue
        unknown = [i for i in ids if i not in by_id]
        bad += [{"code": "unknown_fact", "text": str(i)} for i in unknown]
        if not ids:
            bad.append({"code": "no_citation", "text": text_[:60]})
        cited = [by_id[i] for i in ids if i in by_id]
        bad += validate_text(text_, cited, known_instruments, lang)
    return bad


# -- LLM --------------------------------------------------------------------------------

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sentences": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "facts": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                },
                "required": ["text", "facts"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["sentences"],
    "additionalProperties": False,
}


def fact_aliases(sheet: list[Fact]) -> dict[str, str]:
    """Opaque prompt ids (``f1``, ``f2``, ...) by fact id.

    Real fact ids may contain ledger sequence numbers (``effect.7.TransferIn.price``); a model
    would read them as citable numbers, so the prompt offers aliases instead (#345).
    """
    return {f.id: f"f{i}" for i, f in enumerate(sheet, 1)}


def build_prompt(d: DecisionRecord, sheet: list[Fact], lang: str = "de") -> str:
    alias = fact_aliases(sheet)
    lines = "\n".join(f"{alias[f.id]} | {f.label} | {f.display}" for f in sheet)
    return _txt(lang)["prompt"].format() + lines


def _resolve_aliases(items: list[dict[str, Any]], sheet: list[Fact]) -> list[dict[str, Any]]:
    """Replace prompt aliases in the cited ids by fact ids; unknown ids stay (and are rejected)."""
    back = {a: i for i, a in fact_aliases(sheet).items()}
    out = []
    for it in items:
        ids = it.get("facts")
        if isinstance(ids, list):
            it = {**it, "facts": [back.get(i, i) if isinstance(i, str) else i for i in ids]}
        out.append(it)
    return out


# -- orchestration ----------------------------------------------------------------------


def _row_to_explanation(row: Any, seq: int, sheet: list[Fact], lang: str) -> Explanation:
    sentences = [Sentence(s["text"], tuple(s["facts"]), s.get("key")) for s in
                 json.loads(row.sentences)]  # fmt: skip
    return Explanation(
        row.decision_id, seq, row.source, row.prompt_version, sentences, sheet,
        row.fallback_reason, json.loads(row.violations), True, lang,
    )  # fmt: skip


def explain(
    engine: Engine,
    d: DecisionRecord,
    seq: int,
    events: list[LedgerEvent],
    *,
    provider: LlmProvider | None = None,
    model: str = "",
    lang: str = "de",
) -> Explanation:
    """Explanation of ``d``; ``provider`` is given only when the LLM status is ``ready``."""
    with engine.connect() as c:
        known = {r[0] for r in c.execute(text("SELECT id FROM instrument"))}
    sheet = build_fact_sheet(d, events, known, lang)
    template = template_sentences(d, sheet, lang)
    base = Explanation(d.id, seq, TEMPLATE, PROMPT_VERSION, template, sheet, lang=lang)
    if provider is None or not model:
        return base
    # The cache is per language; German keeps the plain model name (existing rows stay valid).
    key = {"d": d.id, "m": model if lang == "de" else f"{model}@{lang}", "v": PROMPT_VERSION}
    with engine.connect() as c:
        row = c.execute(
            text("SELECT * FROM decision_explanation WHERE decision_id=:d AND model=:m "
                 "AND prompt_version=:v"), key,
        ).fetchone()  # fmt: skip
    if row is not None:
        return _row_to_explanation(row, seq, sheet, lang)
    try:
        res = provider.generate(build_prompt(d, sheet, lang), SCHEMA)
    except LlmError as exc:  # transient: not cached, the template is shown
        base.fallback_reason = f"explain.llm_failed:{exc.code}"
        return base
    items = res.data.get("sentences", []) if isinstance(res.data, dict) else []
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        items = []
    items = _resolve_aliases(items, sheet)
    violations = validate_sentences(items, sheet, known, lang)
    if violations:
        out = Explanation(d.id, seq, TEMPLATE, PROMPT_VERSION, template, sheet,
                          "explain.llm_rejected", violations, lang=lang)  # fmt: skip
    else:
        sentences = [Sentence(i["text"].strip(), tuple(i["facts"])) for i in items]
        out = Explanation(d.id, seq, f"llm:{model}", PROMPT_VERSION, sentences, sheet, lang=lang)
    with engine.begin() as c:
        c.execute(
            text("INSERT OR IGNORE INTO decision_explanation (decision_id, model, prompt_version, "
                 "source, sentences, fallback_reason, violations, created_at) "
                 "VALUES (:d,:m,:v,:s,:t,:r,:x,:at)"),
            {**key, "s": out.source,
             "t": json.dumps([{"text": s.text, "facts": list(s.facts), "key": s.key}
                              for s in out.sentences], ensure_ascii=False),
             "r": out.fallback_reason, "x": json.dumps(out.violations, ensure_ascii=False),
             "at": datetime.now(UTC).isoformat()},
        )  # fmt: skip
    return out
