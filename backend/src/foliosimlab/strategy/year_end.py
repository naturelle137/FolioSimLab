"""Read-only year-end gain realisation proposal.

§ 20 Abs. 9 EStG grants the annual Sparer-Pauschbetrag; § 20 Abs. 6 EStG
requires losses to be offset before it. FIFO (§ 20 Abs. 4 Satz 7 EStG),
fund partial exemptions (§ 20 InvStG), and selling costs (§ 20 Abs. 4 Satz 1
EStG) are calculated by the existing tax engine on a fork. The estimated later
tax saving assumes a later sale taxable at the same rates, with no remaining
allowance or loss pots (§ 32d Abs. 1 EStG, § 4 SolZG). It is not a forecast.
No ledger event produced here is persisted or executed.
"""

from __future__ import annotations

from collections.abc import Set
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import ROUND_FLOOR, Decimal

from foliosimlab.core.events import Fee, Sell
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.money import Money, round_cents
from foliosimlab.tax.engine import (
    FUND_TYPE_UNKNOWN,
    PRE_2009,
    PRE_2018_FUND,
    TaxEngine,
    TaxNotModelled,
)
from foliosimlab.tax.fees import FeeProfile
from foliosimlab.tax.rules import rules_for

QUANTUM = Decimal("0.000000000001")
ZERO = Decimal(0)


@dataclass(frozen=True)
class Sale:
    instrument_id: str
    price: Decimal
    quantity: Decimal
    lots: tuple[tuple[int, Decimal], ...]
    gain: Decimal
    taxable_gain: Decimal
    allowance_used: Decimal
    sell_fee: Decimal
    buy_fee: Decimal
    later_tax_saved: Decimal


def _trial(
    tax: TaxEngine, day: date, iid: str, price: Decimal, qty: Decimal, fees: FeeProfile
) -> tuple[TaxEngine, Decimal, Decimal, Decimal]:
    trial = tax.fork()
    before = trial.summary_for(day.year)
    event = Sell(
        portfolio_id=trial._state.portfolio_id,
        event_time=datetime.combine(day, time.max, UTC),
        instrument_id=iid,
        quantity=qty,
        price=price,
        currency="EUR",
    )
    fee = fees.fee(round_cents(qty * price))
    trial.process(event)
    if fee:
        trial.process(
            Fee(
                portfolio_id=event.portfolio_id,
                event_time=event.event_time,
                amount=Money(fee, "EUR"),
                instrument_id=iid,
            )
        )
    after = trial.summary_for(day.year)
    gain = sum((x.pnl for x in trial._state.realised[len(tax._state.realised) :]), ZERO)
    taxable = after.stock_pnl + after.other_income - before.stock_pnl - before.other_income
    return trial, fee, gain, taxable


def propose(
    tax: TaxEngine,
    day: date,
    prices: dict[str, Decimal],
    fees: FeeProfile,
    used_elsewhere: Decimal,
    locked: Set[str] = frozenset(),
) -> list[Sale]:
    """Find FIFO sales which use at most the remaining allowance, without writing state.

    ``used_elsewhere`` is an annual EUR amount outside this depot. A fund without a
    classification or an unsupported historical tax regime cannot be estimated safely.
    Shares are rounded down to the ledger's 12-decimal quantity precision.
    """
    if not used_elsewhere.is_finite() or used_elsewhere < ZERO:
        raise ValueError("year_end.invalid_allowance")
    rules = rules_for(day.year)
    if rules.year != day.year:
        raise TaxNotModelled("year_end.tax_rules_not_modelled")
    initial = tax.summary_for(day.year)
    total_allowance = rules.pauschbetrag_joint if tax.profile.joint else rules.pauschbetrag_single
    cap = min(initial.allowance, max(total_allowance - used_elsewhere, ZERO))
    if initial.allowance_used >= cap:
        return []
    working = tax.fork()
    result: list[Sale] = []
    for iid in sorted(prices):
        if iid in locked:
            continue
        inst = working.instruments[iid]
        if inst.currency != "EUR" or (inst.type is InstrumentType.ETF and inst.fund_type is None):
            raise TaxNotModelled("year_end.instrument_not_modelled")
        lots = sorted(
            (lot for lot in working._state.lots if lot.instrument_id == iid),
            key=lambda lot: (lot.acquired_at, lot.lot_id),
        )
        if not lots:
            continue
        if prices[iid] <= ZERO:
            raise TaxNotModelled("year_end.price_not_modelled")
        # Evaluate every FIFO boundary, then search within each increasing segment. This
        # does not assume the whole position is profitable when individual lots differ.
        best_qty, best_used = ZERO, working.summary_for(day.year).allowance_used
        prior_qty = ZERO
        candidates: list[Decimal] = []
        for lot in lots:
            prior_qty += lot.quantity
            candidates.append(prior_qty)
        low_qty = ZERO
        for high_qty in candidates:
            high_trial, _, _, _ = _trial(working, day, iid, prices[iid], high_qty, fees)
            high_used = high_trial.summary_for(day.year).allowance_used
            if high_used <= cap:
                if high_used > best_used:
                    best_qty, best_used = high_qty, high_used
            else:
                lo = int((low_qty / QUANTUM).to_integral_value(rounding=ROUND_FLOOR))
                hi = int((high_qty / QUANTUM).to_integral_value(rounding=ROUND_FLOOR))
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    candidate, _, _, _ = _trial(
                        working, day, iid, prices[iid], Decimal(mid) * QUANTUM, fees
                    )
                    if candidate.summary_for(day.year).allowance_used <= cap:
                        lo = mid
                    else:
                        hi = mid - 1
                q = Decimal(lo) * QUANTUM
                if q > ZERO:
                    candidate, _, _, _ = _trial(working, day, iid, prices[iid], q, fees)
                    used = candidate.summary_for(day.year).allowance_used
                    if used > best_used:
                        best_qty, best_used = q, used
            low_qty = high_qty
        if best_qty == ZERO:
            continue
        before = working.summary_for(day.year)
        trial, sell_fee, gain, taxable = _trial(working, day, iid, prices[iid], best_qty, fees)
        if any(f.code in {FUND_TYPE_UNKNOWN, PRE_2009, PRE_2018_FUND} for f in trial.flags):
            raise TaxNotModelled("year_end.tax_case_not_modelled")
        used = trial.summary_for(day.year).allowance_used - before.allowance_used
        if used <= ZERO or gain <= ZERO:
            continue
        realised = trial._state.realised[len(working._state.realised) :]
        buy_fee = fees.fee(round_cents(best_qty * prices[iid]))
        k = working.profile.church_tax_rate
        kapest = round_cents(used * rules.kapest_rate / (1 + rules.kapest_rate * k))
        saved = kapest + round_cents(kapest * rules.soli_rate) + round_cents(kapest * k)
        result.append(
            Sale(
                iid,
                prices[iid],
                best_qty,
                tuple((lot.lot_id, lot.quantity) for lot in realised),
                gain,
                taxable,
                used,
                sell_fee,
                buy_fee,
                saved,
            )
        )
        working = trial
        if working.summary_for(day.year).allowance_used >= cap:
            break
    return result
