"""Natural-language explanations of recorded decisions; numbers are never invented.

A *fact sheet* (stable ids such as ``payload.inputs.total``) is built from the immutable
decision record and the ledger events it caused. The deterministic German **template**
explanation is always available. If an LLM is ready it may phrase the explanation as JSON
sentences that each cite fact ids; the text is accepted only if every number, date and
instrument in a sentence occurs in the facts that sentence cites (German number format,
see :func:`validate_sentences`). Any violation discards the LLM text, the template is
shown and the reason is recorded. Results are cached immutably per decision + model +
prompt version; the decision record is never altered. Not investment advice.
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

PROMPT_VERSION = 1
TEMPLATE = "template"

_DATE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
_INSTRUMENT_KEYS = {"instrument_id", "instrument", "child_instrument_id"}
_SKIP = {"data_refs", "data_ref", "rationale"}

# German labels (the product UI is German in v0.1.x; message keys stay in ``key``).
LABELS = {
    "amount": "Betrag", "instrument_id": "Instrument", "instrument": "Instrument",
    "child_instrument_id": "Abgespaltenes Instrument", "settlement_price": "Abrechnungskurs",
    "quantity": "Menge", "price": "Kurs", "fee": "Gebühr", "value": "Wert",
    "side": "Seite", "excess": "Überhang", "advantage": "Vorteil", "hurdle": "Hürde",
    "action": "Aktion", "total": "Gesamtwert", "cash": "Zahlungsmittel", "gross": "Brutto",
    "net_after_tax": "Netto nach Steuern", "level": "Stufe", "previous_level": "Vorherige Stufe",
    "chosen": "Gewählt", "reason_key": "Grund", "sell": "Verkauf", "buy": "Kauf",
    "weight": "Gewicht", "target": "Ziel", "as_of": "Stichtag", "benchmark": "Benchmark",
}  # fmt: skip
KINDS = {
    "strategy": "Strategieentscheidung", "proposal": "Vorschlag", "dividend": "Dividende",
    "dividend_reinvest": "Wiederanlage", "crisis": "Krisenregel", "spin_off": "Abspaltung",
    "delisting": "Delisting", "cash_merger": "Barabfindung",
}  # fmt: skip
OUTCOMES = {
    "hold": "Halten", "decided": "Entschieden", "executed": "Ausgeführt", "rejected": "Abgelehnt",
    "observe": "Beobachten", "review": "Prüfen", "act": "Handeln", "resolved": "Beendet",
    "skipped": "Übersprungen",
}  # fmt: skip
EVENTS = {
    "Buy": "Kauf", "Sell": "Verkauf", "Fee": "Gebühr", "DividendPaid": "Dividende",
    "TaxPaid": "Steuer gezahlt", "TaxRefund": "Steuer erstattet", "Deposit": "Einzahlung",
    "Withdrawal": "Auszahlung", "Split": "Aktiensplit",
}  # fmt: skip
SIDES = {"buy": "Kauf", "sell": "Verkauf", "hold": "Halten"}
RATIONALES = {
    "strategy.hold.no_price": "Kein Kurs verfügbar; Position halten.",
    "strategy.passive.invest_cashflow": "Verfügbares Kapital passiv investieren.",
    "strategy.core_satellite.hold": "Positionen halten.",
    "strategy.core_satellite.invest": "Zahlungsmittel gemäß Zielgewichten investieren.",
    "strategy.core_satellite.rebalance": "Positionen an Zielgewichte annähern.",
    "strategy.hybrid.hold": "Positionen halten.",
    "strategy.hybrid.invest": "Kapital gemäß Bewertung investieren.",
    "strategy.hybrid.switch": "Positionen aufgrund höherer Bewertung wechseln.",
    "crisis.rationale.observe": "Beobachten: Schwelle erreicht, nur protokolliert.",
    "crisis.rationale.review": "Prüfen: höhere Schwelle erreicht, kein Handel.",
    "crisis.rationale.act": "Handeln: höchste Schwelle erreicht, die Regel der Strategie "
    "wird angewendet.",
    "crisis.rationale.resolved": "Alle Messwerte wieder unter den Schwellen.",
    "crisis.rationale.skipped": "Keine Messung möglich, weil Daten fehlen.",
}  # fmt: skip
REASONS = {
    "no_price_today": "Heute kein Kurs verfügbar",
    "taxable_sell_avoided": "Steuerpflichtiger Verkauf vermieden",
    "advantage_below_hurdle": "Vorteil unterhalb der Hürde",
    "crisis_pause": "Kauf pausiert (Krisenregel)",
    "crisis_data_missing": "Daten für die Krisenregeln fehlen",
    "crisis_disabled": "Krisenregeln deaktiviert",
    "price_stale": "Kurs veraltet", "price_missing": "Kurs fehlt",
    "insufficient_cash": "Zahlungsmittel reichen nicht",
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
}  # fmt: skip
# Upper-case tokens that are not instruments.
SAFE_TOKENS = {"EUR", "USD", "ETF", "TWR", "XIRR", "ISIN", "KI", "FIFO", "GBP", "CHF"}
DISCLAIMER = "Simulation und Erklärung aus gespeicherten Fakten, keine Anlageberatung."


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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"disclaimer": DISCLAIMER}


# -- formatting -------------------------------------------------------------------------


def de_number(value: str | Decimal) -> str:
    d = Decimal(value)
    exp = int(d.as_tuple().exponent)
    if exp < -2:  # drop padding zeros beyond cents (same value)
        d = d.normalize()
        if int(d.as_tuple().exponent) > -2:
            d = d.quantize(Decimal("0.01"))
    return f"{d:,f}".replace(",", "\0").replace(".", ",").replace("\0", ".")


def de_date(d: date | str) -> str:
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d.day:02d}.{d.month:02d}.{d.year}"


def _label(path: str) -> str:
    parts = [p for p in path.split(".") if not p.isdigit()]
    leaf = parts[-1] if parts else path
    return LABELS.get(leaf, leaf.replace("_", " "))


# -- fact sheet -------------------------------------------------------------------------


def _fact(fid: str, value: Any, label: str, instrument: str | None = None) -> Fact | None:
    if value is None or isinstance(value, bool | dict | list):
        return None
    s = value.isoformat() if isinstance(value, date) else str(value)
    if _DATE_ISO.match(s):
        return Fact(fid, "date", s, label, de_date(s), instrument)
    if isinstance(value, int | float | Decimal) or _NUMBER.match(s):
        return Fact(fid, "number", s, label, de_number(s), instrument)
    leaf = fid.rsplit(".", 1)[-1]
    if leaf in _INSTRUMENT_KEYS:
        return Fact(fid, "instrument", s, label, s, s)
    return Fact(fid, "text", s, label, s, instrument)


def _flatten(
    prefix: str, value: Any, instruments: set[str], inst: str | None, out: list[Fact]
) -> None:
    if isinstance(value, dict):
        for k in sorted(value):
            if prefix == "payload" and k in _SKIP:
                continue
            _flatten(f"{prefix}.{k}", value[k], instruments, k if k in instruments else inst, out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _flatten(f"{prefix}.{i}", v, instruments, inst, out)
    elif (f := _fact(prefix, value, _label(prefix), inst)) is not None:
        out.append(f)


def build_fact_sheet(
    d: DecisionRecord, events: Iterable[LedgerEvent], instruments: set[str]
) -> list[Fact]:
    """Facts of one decision with stable ids; ``events`` are the ledger events it caused."""
    out: list[Fact] = []

    def add(f: Fact | None) -> None:
        if f is not None:
            out.append(f)

    add(_fact("decision.day", d.day, "Tag"))
    add(_fact("decision.kind", d.kind, "Typ"))
    add(_fact("decision.outcome", d.outcome, "Ergebnis"))
    add(_fact("decision.strategy", d.strategy_ref, "Strategie"))
    add(_fact("decision.config_version", d.config_version, "Konfigurationsversion"))
    if d.reason_key:
        add(_fact("decision.reason", d.reason_key, "Grund"))
    rationale = d.payload.get("rationale")
    if isinstance(rationale, dict) and rationale.get("key"):
        add(_fact("payload.rationale.key", rationale["key"], "Begründung"))
        _flatten("payload.rationale.params", rationale.get("params") or {}, instruments, None, out)
    elif isinstance(rationale, str):
        add(_fact("payload.rationale.key", rationale, "Begründung"))
    _flatten("payload", d.payload, instruments, None, out)
    # data snapshot: ``bar:<provider>:<instrument>:<date>`` references
    refs = dict(d.payload.get("data_refs") or {})
    if isinstance(d.payload.get("data_ref"), str):
        refs[str(d.payload.get("instrument_id", ""))] = d.payload["data_ref"]
    for iid, ref in sorted(refs.items()):
        parts = str(ref).split(":")
        if len(parts) == 4 and parts[0] == "bar" and _DATE_ISO.match(parts[3]):
            add(_fact(f"snapshot.{iid}.bar_date", parts[3], "Kursdatum", iid))
    # ledger effects (orders, fees, dividends) and the tax they triggered
    caused = [e for e in events if e.decision_id == d.id]
    seqs = {f"{d.portfolio_id}:{e.sequence}" for e in caused}
    taxes = [e for e in events if isinstance(e, TaxPaid | TaxRefund) and e.causation_id in seqs]
    for e in [*caused, *taxes]:
        name = type(e).__name__
        for fld, raw in sorted(encode_event(e).items()):
            if isinstance(raw, dict) and "amount" in raw:
                raw = raw["amount"]
            if isinstance(raw, Decimal | str | int) and fld not in {"kind", "currency"}:
                inst = str(raw) if fld in _INSTRUMENT_KEYS else None
                add(
                    _fact(
                        f"effect.{e.sequence}.{name}.{fld}",
                        raw,
                        f"{EVENTS.get(name, name)} {_label(fld)}",
                        inst,
                    )
                )
    return out


# -- template ---------------------------------------------------------------------------


def _ids(facts: dict[str, Fact], *wanted: str) -> tuple[str, ...]:
    return tuple(i for i in wanted if i in facts)


def template_sentences(d: DecisionRecord, sheet: list[Fact]) -> list[Sentence]:
    """Deterministic explanation straight from the facts (German, with message keys)."""
    f = {x.id: x for x in sheet}
    out: list[Sentence] = []
    kind, outcome = KINDS.get(d.kind, d.kind), OUTCOMES.get(d.outcome, d.outcome)
    out.append(
        Sentence(
            f"Am {f['decision.day'].display} wurde ein Eintrag vom Typ „{kind}“ mit dem Ergebnis "
            f"„{outcome}“ erfasst (Konfigurationsversion {f['decision.config_version'].display}).",
            _ids(f, "decision.day", "decision.kind", "decision.outcome", "decision.config_version"),
            "explain.tpl.header",
        )  # fmt: skip
    )
    rat = f.get("payload.rationale.key")
    if rat is not None and rat.value in RATIONALES:  # free-text rationales are not shown
        out.append(
            Sentence(
                f"Begründung: {RATIONALES.get(rat.value, rat.value)}",
                (rat.id,),
                "explain.tpl.rationale",
            )  # fmt: skip
        )
    if d.reason_key:
        out.append(
            Sentence(
                f"Grund: {REASONS.get(d.reason_key, d.reason_key)}",
                _ids(f, "decision.reason"),
                "explain.tpl.reason",
            )  # fmt: skip
        )
    groups = (
        ("explain.tpl.inputs", "Eingaben der Strategie", "payload.inputs."),
        ("explain.tpl.order", "Betroffene Order", "payload.", None),
        ("explain.tpl.alternatives", "Erwogene Alternativen", "payload.alternatives."),
        ("explain.tpl.proposals", "Vorschläge der Strategie", "payload.proposals."),
        ("explain.tpl.snapshot", "Datengrundlage", "snapshot."),
        ("explain.tpl.effects", "Buchungen und Steuerwirkung", "effect."),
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
            out.append(Sentence("Es wurden keine Alternativen erwogen.", (), "explain.tpl.no_alt"))
            continue
        if members:
            body = "; ".join(f"{x.label}: {_shown(x)}" for x in members)
            out.append(Sentence(f"{title}: {body}.", tuple(x.id for x in members), key))
    return out


def _shown(x: Fact) -> str:
    if x.kind != "text":
        return x.display
    leaf = x.id.rsplit(".", 1)[-1]
    if leaf == "side":
        return SIDES.get(x.value, x.value)
    if leaf == "reason_key":
        return REASONS.get(x.value, x.value)
    return x.value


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
_DATE_RES = (
    (re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b"), "dmy"),
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "ymd"),
    (re.compile(rf"\b(\d{{1,2}})\. ({'|'.join(_MONTHS)}) (\d{{4}})\b"), "dMy"),
)
_TOKEN = re.compile(r"(?<![\w.])[A-Z][A-Z0-9]*(?:[.\-][A-Z0-9]+)*(?![\w])")
_NUM = re.compile(r"\d+(?:\.\d{3})*(?:,\d+)?|\d+")


def _dates(s: str) -> tuple[str, list[date | None]]:
    found: list[date | None] = []
    for rx, mode in _DATE_RES:

        def take(m: re.Match[str], mode: str = mode) -> str:
            try:
                g = m.groups()
                if mode == "dmy":
                    found.append(date(int(g[2]), int(g[1]), int(g[0])))
                elif mode == "ymd":
                    found.append(date(int(g[0]), int(g[1]), int(g[2])))
                else:
                    found.append(date(int(g[2]), _MONTHS.index(g[1]) + 1, int(g[0])))
            except ValueError:
                found.append(None)
            return " "

        s = rx.sub(take, s)
    return s, found


def _dec(s: str) -> Decimal | None:
    try:
        return Decimal(s.replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def validate_text(
    sentence: str, cited: list[Fact], known_instruments: set[str]
) -> list[dict[str, str]]:
    """Violations of one sentence against the facts it cites (empty list: valid).

    Numbers must equal a cited number (or ×100, a percentage of a cited fraction) after
    German-format parsing, dates must equal a cited date, instruments must be cited.
    """
    bad: list[dict[str, str]] = []
    rest, dates = _dates(sentence)
    cited_dates = {x.value for x in cited if x.kind == "date"}
    for dt in dates:
        if dt is None or dt.isoformat() not in cited_dates:
            bad.append({"code": "date_not_in_facts", "text": "invalid" if dt is None else
                        de_date(dt)})  # fmt: skip
    cited_inst = {x.instrument for x in cited if x.instrument} | {
        x.value for x in cited if x.kind == "instrument"
    }
    for tok in _TOKEN.findall(rest):
        if tok in cited_inst or tok in SAFE_TOKENS:
            continue
        if tok in known_instruments or len(tok) > 1:
            bad.append({"code": "instrument_not_in_facts", "text": tok})
    for tok in known_instruments:  # lower-case or mixed-case mentions of a known id
        mentioned = tok not in cited_inst and re.search(rf"(?<!\w){re.escape(tok)}(?!\w)", rest)
        if mentioned and not any(b["text"] == tok for b in bad):
            bad.append({"code": "instrument_not_in_facts", "text": tok})
    rest = _TOKEN.sub(" ", rest)
    allowed: set[Decimal] = set()
    for x in cited:
        if x.kind == "number":
            v = Decimal(x.value)
            allowed |= {v, abs(v), v * 100, abs(v) * 100}
    for m in _NUM.findall(rest):
        parsed = _dec(m)
        if parsed is None or parsed not in allowed:
            bad.append({"code": "number_not_in_facts", "text": m})
    return bad


def validate_sentences(
    items: list[dict[str, Any]], sheet: list[Fact], known_instruments: set[str]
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
        bad += validate_text(text_, cited, known_instruments)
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


def build_prompt(d: DecisionRecord, sheet: list[Fact]) -> str:
    lines = "\n".join(f"{f.id} | {f.label} | {_shown(f)}" for f in sheet)
    return (
        "Erkläre auf Deutsch in wenigen sachlichen Sätzen, warum diese Simulationsentscheidung "
        "so ausgefallen ist. Nutze ausschließlich die folgenden Fakten (id | Bezeichnung | Wert). "
        "Jeder Satz nennt in `facts` die ids der Fakten, auf die er sich stützt. Zahlen, Daten "
        "und Instrumente müssen genau so (deutsche Schreibweise) in den genannten Fakten stehen; "
        "erfinde nichts, rechne nichts, gib keine Empfehlung. Antworte als JSON "
        '{"sentences": [{"text": "...", "facts": ["id"]}]}.\n\n' + lines
    )


# -- orchestration ----------------------------------------------------------------------


def _row_to_explanation(row: Any, seq: int, sheet: list[Fact]) -> Explanation:
    sentences = [Sentence(s["text"], tuple(s["facts"]), s.get("key")) for s in
                 json.loads(row.sentences)]  # fmt: skip
    return Explanation(
        row.decision_id, seq, row.source, row.prompt_version, sentences, sheet,
        row.fallback_reason, json.loads(row.violations), True,
    )  # fmt: skip


def explain(
    engine: Engine,
    d: DecisionRecord,
    seq: int,
    events: list[LedgerEvent],
    *,
    provider: LlmProvider | None = None,
    model: str = "",
) -> Explanation:
    """Explanation of ``d``; ``provider`` is given only when the LLM status is ``ready``."""
    with engine.connect() as c:
        known = {r[0] for r in c.execute(text("SELECT id FROM instrument"))}
    sheet = build_fact_sheet(d, events, known)
    template = template_sentences(d, sheet)
    base = Explanation(d.id, seq, TEMPLATE, PROMPT_VERSION, template, sheet)
    if provider is None or not model:
        return base
    key = {"d": d.id, "m": model, "v": PROMPT_VERSION}
    with engine.connect() as c:
        row = c.execute(
            text("SELECT * FROM decision_explanation WHERE decision_id=:d AND model=:m "
                 "AND prompt_version=:v"), key,
        ).fetchone()  # fmt: skip
    if row is not None:
        return _row_to_explanation(row, seq, sheet)
    try:
        res = provider.generate(build_prompt(d, sheet), SCHEMA)
    except LlmError as exc:  # transient: not cached, the template is shown
        base.fallback_reason = f"explain.llm_failed:{exc.code}"
        return base
    items = res.data.get("sentences", []) if isinstance(res.data, dict) else []
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        items = []
    violations = validate_sentences(items, sheet, known)
    if violations:
        out = Explanation(d.id, seq, TEMPLATE, PROMPT_VERSION, template, sheet,
                          "explain.llm_rejected", violations)  # fmt: skip
    else:
        sentences = [Sentence(i["text"].strip(), tuple(i["facts"])) for i in items]
        out = Explanation(d.id, seq, f"llm:{model}", PROMPT_VERSION, sentences, sheet)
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
