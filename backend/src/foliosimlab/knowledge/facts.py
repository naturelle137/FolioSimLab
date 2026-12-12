"""LLM fact extraction, verified against the source text and XBRL/EDGAR observations.

The model only *proposes* ``(field, value, unit, period, quote, scale)``. Nothing it says becomes
data unless the :class:`KnowledgeStore` checks pass (quote verbatim at the span, number inside the
quote, valid field/unit/period) and, for numbers, no filing observation (XBRL/EDGAR) for the same
entity, field and period disagrees beyond the rounding of the stated figure. The model never
decides. Accepted numeric facts become observations with source ``llm:<model>``,
``available_at`` of the document and ``source_ref`` = ``<document sha256>:<start>-<end>``
(``|x<scale>`` if the quote states a scale such as "million"). Rejected proposals stay in the
knowledge store with their reason key. All LLM calls happen before the first write, so an LLM
failure leaves nothing behind. A re-run with the same model is idempotent.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from foliosimlab.data.observations import ObservationStore
from foliosimlab.data.ports import Observation
from foliosimlab.knowledge.store import (
    NUMERIC_FIELDS,
    TEXT_FIELDS,
    KnowledgeError,
    KnowledgeStore,
    Section,
)
from foliosimlab.llm.port import DEFAULT_SEED, LlmError, LlmProvider

SCALES = (1, 1_000, 1_000_000, 1_000_000_000)
REJECT_XBRL = "knowledge.reject.xbrl_mismatch"
REJECT_FIELD = "knowledge.reject.field_not_requested"
SECTION_LIMIT = 6000  # characters per prompt; longer sections are split on line boundaries


@dataclass(frozen=True)
class Outcome:
    field: str
    period: str
    status: str  # accepted | rejected | duplicate | invalid
    reason_key: str | None = None
    fact_id: str | None = None
    xbrl_match: bool = False  # an XBRL/EDGAR observation confirmed the value


@dataclass
class ExtractionReport:
    document_sha256: str
    model: str
    outcomes: list[Outcome] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(1 for o in self.outcomes if o.status == status)


def schema_for(fields: list[str]) -> dict[str, Any]:
    item = {
        "type": "object",
        "properties": {
            "field": {"type": "string", "enum": fields},
            "value": {"type": ["string", "number"]},
            "unit": {"type": ["string", "null"]},
            "period": {"type": "string"},
            "quote": {"type": "string"},
            "scale": {"type": "integer", "enum": list(SCALES)},
            "section": {"type": "integer"},
            "char_start": {"type": "integer"},
        },
        "required": ["field", "value", "period", "quote"],
    }
    return {
        "type": "object",
        "properties": {"facts": {"type": "array", "items": item}},
        "required": ["facts"],
    }


def build_prompt(section: Section, chunk: str, fields: list[str]) -> str:
    return (
        "Extract facts from the document excerpt below. Answer with JSON only.\n"
        f"Fields: {', '.join(fields)}.\n"
        "For each fact give: field, value (exactly as the figure appears in the quote, no "
        "conversion), unit (ISO currency code, 'shares' or 'pct'; null for text fields), period "
        "(YYYY, YYYY-Q1..Q4, YYYY-H1/H2, YYYY-FY or YYYY-MM-DD), quote (copied verbatim from the "
        "excerpt), scale (1, 1000, 1000000 or 1000000000 if the quote says thousand/million/"
        "billion), section and optionally char_start (offset of the quote in the excerpt). "
        "Omit facts that are not stated. Never guess.\n"
        f"Section {section.ordinal}:\n{chunk}"
    )


def _chunks(text: str) -> list[tuple[int, str]]:
    """``(offset in section, chunk)`` pairs of at most ``SECTION_LIMIT`` characters."""
    out, start, size = [], 0, 0
    lines = text.split("\n")
    pos = 0
    for line in lines:
        if size and size + len(line) + 1 > SECTION_LIMIT:
            out.append((start, text[start : pos - 1]))
            start, size = pos, 0
        size += len(line) + 1
        pos += len(line) + 1
    out.append((start, text[start:]))
    return out


def period_end(period: str) -> datetime:
    """Last day of the stated period, midnight UTC (``observed_at`` convention of the filings)."""
    y = int(period[:4])
    tail = period[5:]
    if len(period) == 10:
        d = date.fromisoformat(period)
    else:
        month = {"Q1": 3, "Q2": 6, "Q3": 9, "Q4": 12, "H1": 6, "H2": 12, "FY": 12, "": 12}[tail]
        d = date(y, month, calendar.monthrange(y, month)[1])
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _tolerance(value: Decimal, scale: int) -> Decimal:
    """Half a unit of the last stated digit, scaled: the rounding the quote itself implies."""
    exp = value.as_tuple().exponent
    return Decimal(5).scaleb(exp - 1 if isinstance(exp, int) else 0) * scale


def _decimal(raw: Any) -> Decimal | None:
    if isinstance(raw, bool):
        return None
    try:
        d = Decimal(str(raw).strip())
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def extract_facts(
    store: KnowledgeStore,
    observations: ObservationStore,
    provider: LlmProvider,
    model: str,
    sha: str,
    fields: list[str] | None = None,
    *,
    seed: int = DEFAULT_SEED,
) -> ExtractionReport:
    doc = store.document(sha)
    if doc is None:
        raise KnowledgeError("knowledge.document_unknown")
    wanted = list(fields) if fields else sorted(set(NUMERIC_FIELDS) | TEXT_FIELDS)
    unknown = [f for f in wanted if f not in NUMERIC_FIELDS and f not in TEXT_FIELDS]
    if unknown:
        raise KnowledgeError("knowledge.field_unknown")
    if not provider.available():
        raise KnowledgeError("knowledge.llm_not_ready")
    method = f"llm:{model}"
    schema = schema_for(wanted)
    sections = store.sections(sha)
    raw: list[tuple[Section, int, dict[str, Any]]] = []  # section, chunk offset, proposal
    try:
        for sec in sections:
            for off, chunk in _chunks(sec.text):
                res = provider.generate(build_prompt(sec, chunk, wanted), schema, seed=seed)
                items = res.data.get("facts") if isinstance(res.data, dict) else None
                if not isinstance(items, list):
                    raise LlmError("llm.bad_response", "facts")
                raw.extend((sec, off, it) for it in items if isinstance(it, dict))
    except LlmError as exc:
        raise KnowledgeError(f"knowledge.llm_failed:{exc.code}") from exc

    report = ExtractionReport(sha, model)
    seen = {
        (f.field, f.period, f.value, f.char_start, f.char_end)
        for f in store.facts(document_sha256=sha)
        if f.method == method
    }
    for sec, off, p in raw:
        report.outcomes.append(_handle(store, observations, doc, sec, off, p, wanted, method, seen))
    return report


def _handle(
    store: KnowledgeStore,
    observations: ObservationStore,
    doc: Any,
    sec: Section,
    off: int,
    p: dict[str, Any],
    wanted: list[str],
    method: str,
    seen: set[Any],
) -> Outcome:
    fld, period, quote = p.get("field"), p.get("period"), p.get("quote")
    if not (isinstance(fld, str) and isinstance(period, str) and isinstance(quote, str) and quote):
        return Outcome(str(fld), str(period), "invalid", "knowledge.reject.proposal_invalid")
    numeric = fld in NUMERIC_FIELDS
    value: Decimal | str | None = _decimal(p.get("value")) if numeric else str(p.get("value"))
    scale = p.get("scale", 1)
    if value is None or scale not in SCALES or isinstance(scale, bool):
        return Outcome(fld, period, "invalid", "knowledge.reject.proposal_invalid")
    unit = p.get("unit") if isinstance(p.get("unit"), str) else None
    # Span: model-given offset in the excerpt (must hit exactly), else first hit in the section.
    given = p.get("char_start")
    if isinstance(given, int) and not isinstance(given, bool):
        idx = off + given
    else:
        idx = sec.text.find(quote)
    if idx < 0:  # quote not in the section: keep the proposal on a placeholder span
        idx = 0
    start = sec.char_start + idx
    end = start + len(quote)
    if end > sec.char_end:  # keep the row insertable; the verbatim check rejects it
        end = max(start + 1, min(sec.char_end, end))
    if p.get("section", sec.ordinal) != sec.ordinal:
        start, end = sec.char_start, sec.char_start + 1
    key = (fld, period, value, start, end)
    if key in seen:
        return Outcome(fld, period, "duplicate")
    seen.add(key)
    fact = store.propose_fact(
        document_sha256=doc.sha256, section=sec.ordinal, char_start=start, char_end=end,
        quote=quote, field=fld, value=value, unit=unit, period=period, method=method,
    )  # fmt: skip
    reason: str | None = None
    matched = False
    try:
        store.validate(fact)
    except KnowledgeError as exc:
        reason = str(exc)
    if reason is None and fld not in wanted:
        reason = REJECT_FIELD
    if reason is None and isinstance(value, Decimal):
        ref = observations.reference_value(doc.entity_id, fld, period_end(period), doc.available_at)
        if ref is not None:
            scaled = value * scale
            same_unit = ref.unit is None or unit is None or ref.unit == unit
            ok = same_unit and abs(scaled - Decimal(str(ref.value))) <= _tolerance(value, scale)
            if ok:
                matched = True
            else:
                reason = REJECT_XBRL
    if reason is not None:
        store.reject(fact.id, reason)
        return Outcome(fld, period, "rejected", reason, fact.id)
    store.accept(fact.id)
    if isinstance(value, Decimal):
        ref_txt = f"{doc.sha256}:{start}-{end}" + (f"|x{scale}" if scale != 1 else "")
        observations.append(
            [
                Observation(
                    entity_id=doc.entity_id, field=fld, value=value * scale, unit=unit,
                    observed_at=period_end(period), available_at=doc.available_at,
                    source=method, source_ref=ref_txt, fetched_at=datetime.now(UTC),
                )
            ]
        )  # fmt: skip
    return Outcome(fld, period, "accepted", None, fact.id, matched)
