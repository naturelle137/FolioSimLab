"""Annual withdrawal report derived from ledger events and valuation snapshots only.

Nothing is stored: the report is a pure function of the immutable events and the daily
``valuation_snapshot`` rows, so it is rebuildable by replay. Per calendar year (by event time)
and in total it reports

- ``net`` – cash paid out: the sum of the ``Withdrawal`` events;
- ``proceeds`` – gross value (quantity x price, cent-rounded) of the sales that funded plan
  withdrawals; ``realised_gain`` – the gain of those sales after the sell fee (the tax base of
  § 20 Abs. 4 Satz 1 EStG, before Teilfreistellung and allowance, FIFO lots of the ledger);
- ``fees`` – ``Fee`` events of those sales; ``taxes`` – ``TaxPaid`` minus ``TaxRefund`` per kind
  (``kapest``, ``soli``, ``kist``) caused by those sales;
- ``gross = net + fees + total taxes`` – what the plan had to raise (equals ``net`` when it was
  paid from cash);
- ``rate = net / value at year start`` and the year-end value.

Attribution: the engine stores the withdrawal key as ``causation_id`` of the Sell and Fee events
of a plan withdrawal; the tax engine stamps its events with ``causation_id = <pid>:<sequence>``
of the event that triggered the settlement. Sales without that key (booked before the report
existed) are not attributed. Value at year start is the last snapshot of the previous year, or
the first snapshot when the portfolio starts in the year; unpriced days give no value.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from foliosimlab.core.events import (
    Fee,
    LedgerEvent,
    Sell,
    TaxPaid,
    TaxRefund,
    Withdrawal,
)
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import round_cents

ZERO = Decimal(0)
KINDS = ("kapest", "soli", "kist")
KEY_PREFIX = "withdrawal:"
CENT = Decimal("0.01")
RATE_QUANT = Decimal("0.0001")
VALUE_MISSING = "withdrawal.value_missing"


@dataclass(frozen=True, slots=True)
class Snapshot:
    day: str  # ISO date
    total: Decimal | None  # None: an instrument was unpriced that day


def _empty() -> dict[str, Any]:
    return {
        "gross": ZERO, "net": ZERO, "proceeds": ZERO, "realised_gain": ZERO, "fees": ZERO,
        "taxes": {k: ZERO for k in KINDS}, "tax_total": ZERO,
    }  # fmt: skip


def withdrawal_report(
    pid: str, events: Sequence[LedgerEvent], snapshots: Sequence[Snapshot]
) -> dict[str, Any]:
    """Return ``{"years": [...], "total": {...}, "flags": [...]}`` (money as strings)."""
    sales: dict[int, str] = {}  # sequence of a plan Sell/Fee -> withdrawal key
    for e in events:
        if isinstance(e, Sell | Fee) and (e.causation_id or "").startswith(KEY_PREFIX):
            sales[e.sequence] = e.causation_id or ""
    gains: dict[int, Decimal] = {}
    for lot in LedgerState.replay(pid, events).realised:
        if lot.sell_sequence in sales:
            gains[lot.sell_sequence] = gains.get(lot.sell_sequence, ZERO) + lot.pnl

    rows: dict[int, dict[str, Any]] = {}

    def row(e: LedgerEvent) -> dict[str, Any]:
        return rows.setdefault(e.event_time.year, _empty())

    for e in events:
        if isinstance(e, Withdrawal):
            row(e)["net"] += e.amount.amount
        elif isinstance(e, Sell) and e.sequence in sales:
            r = row(e)
            r["proceeds"] += round_cents(e.quantity * e.price)
            r["realised_gain"] += gains.get(e.sequence, ZERO)
        elif isinstance(e, Fee) and e.sequence in sales:
            row(e)["fees"] += e.amount.amount
        elif isinstance(e, TaxPaid | TaxRefund) and e.kind in KINDS:
            cause = (e.causation_id or "").rpartition(":")[2]
            if cause.isdigit() and int(cause) in sales and e.causation_id == f"{pid}:{cause}":
                sign = 1 if isinstance(e, TaxPaid) else -1
                r = row(e)
                r["taxes"][e.kind] += sign * e.amount.amount
                r["tax_total"] += sign * e.amount.amount

    withdrawn = [y for y, r in rows.items() if r["net"] or r["proceeds"]]
    if not withdrawn:
        return {"years": [], "total": None, "flags": []}
    last_year = max([int(s.day[:4]) for s in snapshots] + withdrawn)
    by_year: dict[int, list[Snapshot]] = {}
    for s in snapshots:
        by_year.setdefault(int(s.day[:4]), []).append(s)

    out: list[dict[str, Any]] = []
    flags: set[str] = set()
    total = _empty()
    for y in range(min(withdrawn), last_year + 1):
        r = rows.get(y) or _empty()
        r["gross"] = r["net"] + r["fees"] + r["tax_total"]
        prev = by_year.get(y - 1)
        cur = by_year.get(y)
        start = prev[-1] if prev else cur[0] if cur else None
        start_v = None if start is None else start.total
        end_v = cur[-1].total if cur else None
        if (start is not None and start_v is None) or (cur and end_v is None):
            flags.add(VALUE_MISSING)
        rate = (
            None if not start_v else (r["net"] / start_v).quantize(RATE_QUANT)
        )  # fraction, e.g. 0.0400 = 4 %
        out.append(_out(y, r, start_v, end_v, rate))
        for k in ("gross", "net", "proceeds", "realised_gain", "fees", "tax_total"):
            total[k] += r[k]
        for k in KINDS:
            total["taxes"][k] += r["taxes"][k]
    final = next((s.total for s in reversed(snapshots)), None)
    return {
        "years": out,
        "total": _out(None, total, None, final, None),
        "flags": sorted(flags),
    }


def _out(
    year: int | None, r: dict[str, Any], start: Decimal | None, end: Decimal | None,
    rate: Decimal | None,
) -> dict[str, Any]:  # fmt: skip
    def s(v: Decimal | None) -> str | None:
        return None if v is None else str(v.quantize(CENT))  # all inputs are cent-exact

    return {
        "year": year,
        "gross": s(r["gross"]),
        "net": s(r["net"]),
        "proceeds": s(r["proceeds"]),
        "realised_gain": s(r["realised_gain"]),
        "fees": s(r["fees"]),
        "taxes": {k: s(v) for k, v in r["taxes"].items()},
        "tax_total": s(r["tax_total"]),
        "start_value": s(start),
        "end_value": s(end),
        "rate": None if rate is None else str(rate),
    }
