"""Concentration proposals for real depots (#378): immutable advisory decisions, never orders.

One decision of kind ``concentration_proposal`` per depot and dominating exposure while it is
open; a response (``accepted``/``dismissed`` with a reason) is a second immutable decision of
kind ``concentration_response``. After a response the same exposure is not proposed again for
``COOLDOWN_DAYS`` days. Nothing here books a ledger event. Basis and assumptions:
``strategy.concentration``.

A fund without imported look-through holdings is judged by its index (``data.universe``): a
broad one is no concentrated position, a narrow one is treated like any holding, one with an
unknown index is not assessed and only named (``unassessed``). Stored proposals that today's
rule would not make are not listed any more; the decision records stay.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from foliosimlab.app import watch_rules
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import TAX_BOOKINGS, TransferIn
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import round_cents
from foliosimlab.data.holdings import HoldingsStore
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.data.universe import fund_index
from foliosimlab.perf.risk import Position, compute_risk
from foliosimlab.sim.basis import day_prices
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, Simulator, booked_fund_prices
from foliosimlab.sim.received import instrument_map
from foliosimlab.strategy import concentration as rule
from foliosimlab.strategy.year_end import _trial
from foliosimlab.tax.engine import (
    FUND_TYPE_UNKNOWN,
    PRE_2009,
    PRE_2018_FUND,
    TaxEngine,
    TaxNotModelled,
)

KIND = "concentration_proposal"
RESPONSE = "concentration_response"
COOLDOWN_DAYS = 30
RULE = "concentration"


def _iso(record: Any) -> dict[str, Any]:
    data = asdict(record)
    data["day"] = record.day.isoformat()
    return data


def _superseded(payload: dict[str, Any]) -> bool:
    """A stored proposal on a fund without look-through that is not a narrow index fund."""
    if payload.get("look_through") != "not_looked_through":
        return False
    index = fund_index(payload["key"])
    return index is None or index.broad


def status(engine: Engine, pid: str, today: date) -> dict[str, Any]:
    """Open proposals and those answered within the cool-down, newest first."""
    from foliosimlab.decisions.records import list_decisions

    decisions = list_decisions(engine, pid)
    responses = {d.payload.get("proposal_id"): d for d in decisions if d.kind == RESPONSE}
    items = []
    for d in reversed([d for d in decisions if d.kind == KIND and not _superseded(d.payload)]):
        response = responses.get(d.id)
        if response is not None and (today - response.day).days >= COOLDOWN_DAYS:
            continue
        items.append(
            {
                "status": response.outcome if response else "open",
                "proposal": _iso(d),
                "response": _iso(response) if response else None,
            }
        )
    return {
        "status": "open" if any(i["status"] == "open" for i in items) else "none",
        "items": items,
    }


def _blocked(engine: Engine, pid: str, key: str, today: date) -> bool:
    """An open proposal or an answer within the cool-down exists for this exposure."""
    for item in status(engine, pid, today)["items"]:
        if item["proposal"]["payload"]["key"] == key:
            return True
    return False


def sale_figures(
    tax: TaxEngine,
    day: date,
    iid: str,
    quantity: Decimal,
    price: Decimal,
    fees: Any,
    opening: set[int],
) -> dict[str, Any]:
    inst = tax.instruments[iid]
    if inst.currency != "EUR" or (inst.type is InstrumentType.ETF and inst.fund_type is None):
        raise TaxNotModelled("concentration.instrument_not_modelled")
    before = tax.summary_for(day.year)
    trial, fee, gain, _ = _trial(tax, day, iid, price, quantity, fees)
    if any(f.code in {FUND_TYPE_UNKNOWN, PRE_2009, PRE_2018_FUND} for f in trial.flags):
        raise TaxNotModelled("concentration.tax_case_not_modelled")
    after = trial.summary_for(day.year)
    taxes = (after.kapest + after.soli + after.church_tax) - (
        before.kapest + before.soli + before.church_tax
    )
    realised = trial._state.realised[len(tax._state.realised) :]
    proceeds = round_cents(quantity * price)
    return {
        "quantity": str(quantity),
        "price": str(price),
        "proceeds": str(proceeds),
        "gain": str(gain),
        "fee": str(fee),
        "tax": str(taxes),
        "net": str(proceeds - fee - taxes),
        "estimated": any(lot.lot_id in opening for lot in realised),
        "allowance_left": str(max(after.allowance - after.allowance_used, Decimal(0))),
    }


def build_tax(
    sim: Simulator,
    engine: Engine,
    store: MarketStore,
    pid: str,
    cfg: Any,
    events: list[Any],
    day: date,
) -> TaxEngine:
    """The tax engine of a depot replayed to ``day`` (without booked tax events)."""
    ledger = sim.ledger
    instruments = instrument_map(ledger, cfg.instruments, events)
    split_rules = sim.split_rules_from(pid)
    tax = TaxEngine(
        pid,
        instruments,
        cfg.tax_profile(),
        booked_fund_prices(engine, store, pid, split_rules, day),
        split_rules,
        sim.credit_rules_from(pid),
        events,
    )
    for event in events:
        if not isinstance(event, TAX_BOOKINGS):
            tax.process(event)
    tax.start_day(day)
    return tax


@dataclass(frozen=True)
class _Exposures:
    sim: Simulator
    cfg: Any
    day: date
    events: list[Any]
    store: MarketStore
    held: dict[str, Decimal]
    isin: dict[str, str | None]
    prices: dict[str, tuple[Decimal, str]]
    risk: dict[str, Any]


def _exposures(engine: Engine, data_dir: Path, pid: str) -> _Exposures | str:
    """The weights of a real depot on its last simulated day, or the status why there are none."""
    sim = Simulator(LedgerService(engine), MarketStore(data_dir), engine)
    cfg = sim.config(pid)
    if not cfg.opening_positions:
        return "not_real"
    day = sim.last_day(pid)
    if day is None:
        return "missing_data"
    ledger = sim.ledger
    events = [e for e in ledger.events(pid) if e.event_time.date() <= day]
    state = LedgerState.replay(pid, events, ledger.get_portfolio(pid).allow_negative_cash)
    store = MarketStore(data_dir).cached()
    held = state.positions()
    booked = day_prices(
        engine, store, cfg, pid, MAX_STALENESS_DAYS, events, state.allow_negative_cash, held, day
    )
    if booked is None:
        return "missing_data"
    holdings = HoldingsStore(engine)
    positions: list[Position] = []
    isin: dict[str, str | None] = {}
    prices: dict[str, tuple[Decimal, str]] = {}
    for iid, qty in sorted(held.items()):
        inst = ledger.get_instrument(iid)
        price = booked.get(iid)
        value = None
        if price is not None and price.close is not None and price.bar_date is not None:
            value = round_cents(qty * price.close)
            prices[iid] = (price.close, price.bar_date.isoformat())
        kind = "equity" if inst.type is InstrumentType.STOCK else "fund"
        version = holdings.as_of(iid, day) if kind == "fund" else None
        isin[iid] = inst.isin
        positions.append(Position(iid, value, inst.currency, kind, None, inst.isin, version))
    risk = compute_risk(positions, look_through=True)
    if risk["status"] == "empty":
        return "none"
    if risk["status"] != "ok":
        return "missing_data"
    return _Exposures(sim, cfg, day, events, store, held, isin, prices, risk)


def _fund_without_look_through(found: _Exposures, pos: dict[str, Any]) -> str | None:
    """The held fund behind ``pos`` when it has no usable look-through holdings, else ``None``."""
    key = pos["instrument_id"]
    direct = sorted(i for i in found.held if i == key or found.isin[i] == key)
    opaque = set(found.risk["not_looked_through"])
    return direct[0] if direct and set(direct) <= opaque else None


def _dominating(found: _Exposures, limit: Decimal) -> list[dict[str, Any]]:
    return [
        p
        for p in found.risk["positions"]
        if not p["instrument_id"].startswith("unknown:") and Decimal(p["weight"]) > limit
    ]


def unassessed(engine: Engine, data_dir: Path, pid: str) -> list[dict[str, str]]:
    """Funds above the threshold that are not judged: no look-through and no known index."""
    if not watch_rules.enabled(engine, RULE):
        return []
    found = _exposures(engine, data_dir, pid)
    if isinstance(found, str):
        return []
    master = InstrumentMaster(engine)
    out = []
    for pos in _dominating(found, watch_rules.threshold(engine, RULE)):
        iid = _fund_without_look_through(found, pos)
        if iid is not None and fund_index(found.isin[iid] or iid) is None:
            named = master.get(iid)
            out.append({"instrument_id": iid, "name": named.name if named else iid})
    return out


def generate(engine: Engine, data_dir: Path, pid: str, today: date) -> dict[str, Any]:
    """Evaluate the last simulated day; create one proposal per newly dominating exposure."""
    if not watch_rules.enabled(engine, RULE):
        return {"status": "disabled"}
    limit = watch_rules.threshold(engine, RULE)
    found = _exposures(engine, data_dir, pid)
    if isinstance(found, str):
        return {"status": found}
    sim, cfg, day = found.sim, found.cfg, found.day
    events, store, held = found.events, found.store, found.held
    isin, prices, risk = found.isin, found.prices, found.risk
    total = Decimal(risk["total"])
    dominating = _dominating(found, limit)
    created: list[dict[str, Any]] = []
    master = InstrumentMaster(engine)
    tax: TaxEngine | None = None
    opening = {e.sequence for e in events if isinstance(e, TransferIn)}
    for pos in dominating:
        key = pos["instrument_id"]
        fund = _fund_without_look_through(found, pos)
        if fund is not None:
            index = fund_index(isin[fund] or fund)
            if index is None or index.broad:
                continue
        if _blocked(engine, pid, key, today):
            continue
        exposure = Decimal(pos["value"])
        affected = {i for i in held if i == key or isin[i] == key or i in pos["via"]}
        direct = sorted(i for i in held if i == key or isin[i] == key)
        label_iid = direct[0] if direct else key
        named = master.get(label_iid)
        name = named.name if named else key
        plans = cfg.savings_plans or ()
        active = rule.active_plans(plans, day.year, day.month)
        monthly = sum((p.amount for p in active), Decimal(0))
        moves = rule.redirect(plans, affected, day.year, day.month)
        into = sum((p.amount for p in active if p.instrument_id in affected), Decimal(0))
        redirect: dict[str, Any] | None = None
        if moves is not None:
            redirect = {
                "moves": [
                    {
                        "plan_id": m.plan_id,
                        "instrument_id": m.instrument_id,
                        "name": getattr(master.get(m.instrument_id), "name", m.instrument_id),
                        "old_amount": str(m.old_amount),
                        "new_amount": str(m.new_amount),
                    }
                    for m in moves
                ],
                "months_after": rule.months_until_below(exposure, total, monthly, limit),
                "months_before": rule.months_without_redirect(
                    exposure, total, into, monthly, limit
                ),
            }
        elif into:
            redirect = {"moves": [], "reason": "no_other_plan"}
        # Second option: sell down to the threshold; only a direct holding can be sold.
        sale: dict[str, Any] | None
        value = rule.sale_value_to_threshold(exposure, total, limit)
        try:
            if len(direct) != 1 or direct[0] not in prices:
                raise TaxNotModelled("concentration.not_directly_held")
            iid = direct[0]
            close, price_date = prices[iid]
            qty = rule.sale_quantity(value, close, held[iid])
            if qty * close < value:
                raise TaxNotModelled("concentration.direct_part_too_small")
            if tax is None:
                tax = build_tax(sim, engine, store, pid, cfg, events, day)
            sale = {
                "instrument_id": iid,
                "name": name,
                "price_date": price_date,
                **sale_figures(tax, day, iid, qty, close, cfg.fees(), opening),
            }
        except (TaxNotModelled, ValueError, KeyError) as exc:
            sale = {"status": "not_modelled", "reason": str(exc)}
        payload = {
            "key": key,
            "name": name,
            "as_of": day.isoformat(),
            "weight": pos["weight"],
            "threshold": str(limit),
            "value": pos["value"],
            "total": risk["total"],
            "look_through": pos["look_through"],
            "via": pos["via"],
            "not_looked_through": risk["not_looked_through"],
            "redirect": redirect,
            "sale": sale,
            "alternative": "do_nothing",
        }
        if _insert(engine, pid, today, payload):
            created.append(status(engine, pid, today)["items"][0]["proposal"])
    notices = unassessed(engine, data_dir, pid)
    return {**status(engine, pid, today), "created": created, "unassessed": notices}


def _insert(engine: Engine, pid: str, today: date, payload: dict[str, Any]) -> bool:
    from foliosimlab.decisions.records import DecisionRecord, insert_decisions

    with engine.connect() as c:
        c.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            open_ids = c.execute(
                text(
                    "SELECT p.id FROM decision p WHERE p.portfolio_id=:p AND p.kind=:k "
                    "AND json_extract(p.payload,'$.key')=:key AND NOT EXISTS ("
                    "SELECT 1 FROM decision r WHERE r.portfolio_id=:p AND r.kind=:r "
                    "AND json_extract(r.payload,'$.proposal_id')=p.id)"
                ),
                {"p": pid, "k": KIND, "r": RESPONSE, "key": payload["key"]},
            ).first()
            if open_ids:
                c.rollback()
                return False
            ordinal = c.execute(
                text(
                    "SELECT COALESCE(MAX(ordinal),0)+1 FROM decision "
                    "WHERE portfolio_id=:p AND day=:d"
                ),
                {"p": pid, "d": today.isoformat()},
            ).scalar_one()
            insert_decisions(
                c,
                [
                    DecisionRecord(
                        str(uuid4()), pid, today, ordinal, KIND, "advisory", "proposed",
                        payload=payload,
                    )
                ],
            )  # fmt: skip
            c.commit()
            return True
        except BaseException:
            c.rollback()
            raise


def resolve(
    engine: Engine, pid: str, proposal_id: str, action: str, reason: str, today: date
) -> dict[str, Any]:
    from foliosimlab.decisions.records import DecisionRecord, insert_decisions

    if action not in ("accepted", "dismissed") or not reason.strip() or len(reason) > 2000:
        raise ValueError("concentration.invalid_response")
    with engine.connect() as c:
        c.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            row = c.execute(
                text("SELECT id FROM decision WHERE id=:id AND portfolio_id=:p AND kind=:k"),
                {"id": proposal_id, "p": pid, "k": KIND},
            ).first()
            exists = c.execute(
                text(
                    "SELECT 1 FROM decision WHERE portfolio_id=:p AND kind=:k "
                    "AND json_extract(payload,'$.proposal_id')=:id"
                ),
                {"id": proposal_id, "p": pid, "k": RESPONSE},
            ).first()
            if row is None or exists:
                raise ValueError("concentration.not_open")
            ordinal = c.execute(
                text(
                    "SELECT COALESCE(MAX(ordinal),0)+1 FROM decision "
                    "WHERE portfolio_id=:p AND day=:d"
                ),
                {"p": pid, "d": today.isoformat()},
            ).scalar_one()
            insert_decisions(
                c,
                [
                    DecisionRecord(
                        str(uuid4()), pid, today, ordinal, RESPONSE, "advisory", action,
                        payload={"proposal_id": proposal_id, "reason": reason.strip()},
                    )
                ],
            )  # fmt: skip
            c.commit()
        except BaseException:
            c.rollback()
            raise
    return status(engine, pid, today)
