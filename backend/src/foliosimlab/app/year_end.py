"""Generate and resolve immutable year-end advisory decisions, never ledger events."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from foliosimlab.app import watch_rules
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import TAX_BOOKINGS, TransferIn
from foliosimlab.core.ledger import LedgerState
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import DecisionRecord, insert_decisions, list_decisions
from foliosimlab.sim.basis import day_prices
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, Simulator, booked_fund_prices
from foliosimlab.sim.received import instrument_map
from foliosimlab.strategy.year_end import propose
from foliosimlab.tax.engine import TaxEngine, TaxNotModelled
from foliosimlab.tax.rules import rules_for

SETTING = "year_end_allowance"
KIND = "year_end_proposal"
RESPONSE = "year_end_response"


def allowance_used_elsewhere(engine: Engine, pid: str, year: int) -> Decimal | None:
    with engine.connect() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key=:key"), {"key": SETTING}).scalar()
    values = json.loads(row) if row else {}
    value = values.get(pid, {}).get(str(year))
    return None if value is None else Decimal(value)


def save_allowance(engine: Engine, pid: str, year: int, amount: Decimal) -> None:
    if (
        year < 2009
        or not amount.is_finite()
        or amount < 0
        or amount != amount.quantize(Decimal(".01"))
    ):
        raise ValueError("year_end.invalid_allowance")
    with engine.begin() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key=:key"), {"key": SETTING}).scalar()
        values = json.loads(row) if row else {}
        values.setdefault(pid, {})[str(year)] = str(amount)
        c.execute(
            text(
                "INSERT INTO setting (key,value) VALUES (:key,:value) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            ),
            {"key": SETTING, "value": json.dumps(values, sort_keys=True)},
        )


def status(engine: Engine, pid: str, today: date) -> dict[str, Any]:
    decisions = list_decisions(engine, pid)
    proposals = [d for d in decisions if d.kind == KIND and d.day.year == today.year]
    proposal = proposals[-1] if proposals else None
    response = next(
        (
            d
            for d in reversed(decisions)
            if d.kind == RESPONSE and proposal and d.payload.get("proposal_id") == proposal.id
        ),
        None,
    )
    if proposal:
        proposal_data = asdict(proposal)
        proposal_data["day"] = proposal.day.isoformat()
        response_data = asdict(response) if response else None
        if response is not None and response_data is not None:
            response_data["day"] = response.day.isoformat()
        return {
            "status": response.outcome if response else "open",
            "proposal": proposal_data,
            "response": response_data,
        }
    return {
        "status": "needs_allowance"
        if allowance_used_elsewhere(engine, pid, today.year) is None
        else "none",
        "proposal": None,
        "response": None,
    }


def generate(engine: Engine, data_dir: Path, pid: str, today: date) -> dict[str, Any]:
    """Evaluate on the last completed day using only its known events and closes."""
    if not watch_rules.enabled(engine, "year_end"):
        return {"status": "disabled"}
    if not (date(today.year, 11, 15) <= today <= date(today.year, 12, 31)):
        return {"status": "out_of_season"}
    sim = Simulator(LedgerService(engine), MarketStore(data_dir), engine)
    cfg = sim.config(pid)
    if not cfg.opening_positions:
        return {"status": "not_real"}
    previous = status(engine, pid, today)
    if previous["proposal"]:
        return previous
    amount = allowance_used_elsewhere(engine, pid, today.year)
    if amount is None:
        return {"status": "needs_allowance"}
    day = sim.last_day(pid)
    if day is None or day != today:
        return {"status": "missing_data"}
    ledger = sim.ledger
    events = [e for e in ledger.events(pid) if e.event_time.date() <= day]
    state = LedgerState.replay(pid, events, ledger.get_portfolio(pid).allow_negative_cash)
    store = MarketStore(data_dir).cached()
    positions = state.positions()
    prices = {}
    price_dates = {}
    booked = day_prices(
        engine,
        store,
        cfg,
        pid,
        MAX_STALENESS_DAYS,
        events,
        state.allow_negative_cash,
        positions,
        day,
    )
    if booked is None:
        return {"status": "missing_data"}
    for iid in sorted(positions):
        if iid in cfg.locked():
            continue
        r = booked.get(iid)
        if r is None:
            return {"status": "missing_data", "instrument_id": iid}
        if r.close is None or r.bar_date is None or (today - r.bar_date).days > MAX_STALENESS_DAYS:
            return {"status": "missing_data", "instrument_id": iid}
        prices[iid] = r.close
        price_dates[iid] = r.bar_date.isoformat()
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
    try:
        for event in events:
            if not isinstance(event, TAX_BOOKINGS):
                tax.process(event)
        tax.start_day(day)
        sales = propose(tax, day, prices, cfg.fees(), amount, set(cfg.locked()))
    except (TaxNotModelled, ValueError):
        return {"status": "not_modelled"}
    if not sales:
        return {"status": "none"}
    master = InstrumentMaster(engine)
    opening = {e.sequence for e in events if isinstance(e, TransferIn)}
    rows = []
    for sale in sales:
        inst = master.get(sale.instrument_id)
        rows.append(
            {
                "instrument_id": sale.instrument_id,
                "name": inst.name if inst else sale.instrument_id,
                "price": str(sale.price),
                "price_date": price_dates[sale.instrument_id],
                "quantity": str(sale.quantity),
                "lots": [
                    {"id": lot, "quantity": str(q), "estimated": lot in opening}
                    for lot, q in sale.lots
                ],
                "gain": str(sale.gain),
                "taxable_gain": str(sale.taxable_gain),
                "allowance_used": str(sale.allowance_used),
                "sell_fee": str(sale.sell_fee),
                "buy_fee": str(sale.buy_fee),
                "later_tax_saved": str(sale.later_tax_saved),
            }
        )
    allowance = tax.summary_for(today.year)
    rules = rules_for(today.year)
    total_allowance = rules.pauschbetrag_joint if tax.profile.joint else rules.pauschbetrag_single
    available = min(allowance.allowance, max(total_allowance - amount, Decimal(0)))
    payload = {
        "year": today.year,
        "as_of": day.isoformat(),
        "used_elsewhere": str(amount),
        "allowance_before": str(
            max(
                available - allowance.allowance_used,
                Decimal(0),
            )
        ),
        "sales": rows,
        "estimated": bool(opening),
        "alternative": "do_nothing",
    }
    created = False
    with engine.connect() as c:
        c.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            existing = c.execute(
                text(
                    "SELECT id FROM decision WHERE portfolio_id=:p AND kind=:k "
                    "AND day>=:start AND day<=:end LIMIT 1"
                ),
                {"p": pid, "k": KIND, "start": f"{today.year}-01-01", "end": f"{today.year}-12-31"},
            ).first()
            if not existing:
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
                            str(uuid4()),
                            pid,
                            today,
                            ordinal,
                            KIND,
                            "advisory",
                            "proposed",
                            payload=payload,
                        )
                    ],
                )
                created = True
            c.commit()
        except BaseException:
            c.rollback()
            raise
    return {**status(engine, pid, today), "created": created}


def resolve(
    engine: Engine, pid: str, proposal_id: str, action: str, reason: str, today: date
) -> dict[str, Any]:
    if action not in ("accepted", "dismissed") or not reason.strip() or len(reason) > 2000:
        raise ValueError("year_end.invalid_response")
    with engine.connect() as c:
        c.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            row = c.execute(
                text("SELECT day FROM decision WHERE id=:id AND portfolio_id=:p AND kind=:k"),
                {"id": proposal_id, "p": pid, "k": KIND},
            ).first()
            exists = c.execute(
                text(
                    "SELECT 1 FROM decision WHERE portfolio_id=:p AND kind=:k "
                    "AND json_extract(payload,'$.proposal_id')=:id"
                ),
                {"id": proposal_id, "p": pid, "k": RESPONSE},
            ).first()
            if row is None or exists or date.fromisoformat(row.day).year != today.year:
                raise ValueError("year_end.not_open")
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
                        str(uuid4()),
                        pid,
                        today,
                        ordinal,
                        RESPONSE,
                        "advisory",
                        action,
                        payload={"proposal_id": proposal_id, "reason": reason.strip()},
                    )
                ],
            )
            c.commit()
        except BaseException:
            c.rollback()
            raise
    return status(engine, pid, today)
