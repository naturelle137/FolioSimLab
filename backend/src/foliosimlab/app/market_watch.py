"""Crisis review and opportunity top-up proposals for real depots (#379): advisory, never orders.

A proposal is an immutable decision of kind ``crisis_proposal`` or ``opportunity_proposal``
(payload key = instrument id); an answer (``accepted``/``dismissed`` with a reason) is a second
immutable decision of kind ``market_watch_response``. Per rule and instrument at most one
proposal is open; after an answer the same instrument is quiet for ``COOLDOWN_DAYS`` days; per
depot and rule at most ``WEEKLY_LIMIT`` proposals are created within ``WEEK_DAYS`` days
(deepest first). Nothing here books a ledger event. Basis and assumptions:
``strategy.market_watch``.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from foliosimlab.app import watch_rules
from foliosimlab.app.concentration import build_tax, sale_figures
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import TransferIn
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import round_cents
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.sim.basis import day_prices
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, Simulator
from foliosimlab.strategy import market_watch as rule
from foliosimlab.tax.engine import TaxEngine, TaxNotModelled

CRISIS = "crisis"
OPPORTUNITY = "opportunity"
KINDS = {CRISIS: "crisis_proposal", OPPORTUNITY: "opportunity_proposal"}
RESPONSE = "market_watch_response"
COOLDOWN_DAYS = 30
WEEK_DAYS = 7
WEEKLY_LIMIT = 2


def plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _iso(record: Any) -> dict[str, Any]:
    data = asdict(record)
    data["day"] = record.day.isoformat()
    return data


def _capped(proposal: dict[str, Any]) -> dict[str, Any]:
    """Proposals stored before #403 may name *act*; a single holding stops at *review*."""
    if proposal["payload"].get("level") == "act":
        proposal["payload"] = {**proposal["payload"], "level": "review"}
    return proposal


def status(engine: Engine, pid: str, today: date) -> dict[str, Any]:
    """Open proposals and those answered within the cool-down, newest first."""
    from foliosimlab.decisions.records import list_decisions

    decisions = list_decisions(engine, pid)
    responses = {d.payload.get("proposal_id"): d for d in decisions if d.kind == RESPONSE}
    items = []
    for d in reversed([d for d in decisions if d.kind in KINDS.values()]):
        response = responses.get(d.id)
        if response is not None and (today - response.day).days >= COOLDOWN_DAYS:
            continue
        items.append(
            {
                "status": response.outcome if response else "open",
                "proposal": _capped(_iso(d)),
                "response": _iso(response) if response else None,
            }
        )
    return {
        "status": "open" if any(i["status"] == "open" for i in items) else "none",
        "items": items,
    }


def _blocked(items: list[dict[str, Any]], kind: str, key: str) -> bool:
    return any(
        i["proposal"]["kind"] == kind and i["proposal"]["payload"]["key"] == key for i in items
    )


def _created_this_week(engine: Engine, pid: str, kind: str, today: date) -> int:
    with engine.connect() as c:
        return int(
            c.execute(
                text(
                    "SELECT COUNT(*) FROM decision WHERE portfolio_id=:p AND kind=:k AND day>:since"
                ),
                {"p": pid, "k": kind, "since": (today - timedelta(days=WEEK_DAYS)).isoformat()},
            ).scalar_one()
        )


def generate(engine: Engine, data_dir: Path, pid: str, today: date) -> dict[str, Any]:
    """Evaluate the last simulated day for both rules; create the proposals that are due.

    ``not_modelled`` lists the instruments a rule could not evaluate, with a reason code.
    """
    rules = watch_rules.get_rules(engine)
    if not any(rules[name]["enabled"] for name in KINDS):
        return {"status": "disabled", "items": []}
    sim = Simulator(LedgerService(engine), MarketStore(data_dir), engine)
    cfg = sim.config(pid)
    if not cfg.opening_positions:
        return {"status": "not_real", "items": []}
    day = sim.last_day(pid)
    if day is None:
        return {"status": "missing_data", "items": []}
    ledger = sim.ledger
    events = [e for e in ledger.events(pid) if e.event_time.date() <= day]
    state = LedgerState.replay(pid, events, ledger.get_portfolio(pid).allow_negative_cash)
    store = MarketStore(data_dir).cached()
    held = {iid: q for iid, q in state.positions().items() if q > 0}
    booked = day_prices(
        engine, store, cfg, pid, MAX_STALENESS_DAYS, events, state.allow_negative_cash, held, day
    )
    if booked is None:
        return {"status": "missing_data", "items": []}
    master = InstrumentMaster(engine)
    opening = {e.sequence for e in events if isinstance(e, TransferIn)}
    not_modelled: list[dict[str, str]] = []
    due: dict[str, list[tuple[Decimal, dict[str, Any]]]] = {CRISIS: [], OPPORTUNITY: []}
    tax: TaxEngine | None = None
    plans = cfg.savings_plans or ()
    active = [p for p in plans if p.pays_in(day.year, day.month)]
    fees = cfg.fees()
    for iid in sorted(held):
        inst = ledger.get_instrument(iid)
        named = master.get(iid)
        name = named.name if named else iid
        price = booked.get(iid)
        stock = inst.type is InstrumentType.STOCK
        try:
            series = rule.adjusted_series(store.bars(iid), day)
        except rule.NotModelled as exc:
            not_modelled.append({"instrument_id": iid, "name": name, "reason": str(exc)})
            continue
        if rules[CRISIS]["enabled"]:
            threshold = Decimal(rules[CRISIS]["threshold"])
            try:
                rule.require_year(series)
                dd = rule.drawdown(series)
                level = rule.level_of(dd.depth, threshold)
                if level == "review":
                    sale: dict[str, Any]
                    try:
                        if price is None or price.close is None or price.bar_date is None:
                            raise TaxNotModelled("market_watch.no_price")
                        if tax is None:
                            tax = build_tax(sim, engine, store, pid, cfg, events, day)
                        sale = {
                            "instrument_id": iid,
                            "name": name,
                            "price_date": price.bar_date.isoformat(),
                            **sale_figures(tax, day, iid, held[iid], price.close, fees, opening),
                        }
                    except (TaxNotModelled, ValueError, KeyError) as exc:
                        sale = {"status": "not_modelled", "reason": str(exc)}
                    due[CRISIS].append(
                        (
                            dd.depth,
                            {
                                "key": iid,
                                "name": name,
                                "as_of": day.isoformat(),
                                "level": level,
                                "threshold": str(threshold),
                                "levels": {k: str(v) for k, v in rule.levels(threshold).items()},
                                "drawdown": str(dd.depth),
                                "peak": plain(dd.peak),
                                "peak_day": dd.peak_day.isoformat(),
                                "price": plain(dd.price),
                                "price_day": dd.day.isoformat(),
                                "history": rule.episodes(series),
                                "sale": sale,
                                "alternative": "do_nothing",
                            },
                        )
                    )
            except rule.NotModelled as exc:
                not_modelled.append({"instrument_id": iid, "name": name, "reason": str(exc)})
        instalment = sum((p.amount for p in active if p.instrument_id == iid), Decimal(0))
        if rules[OPPORTUNITY]["enabled"] and instalment > 0:
            threshold = Decimal(rules[OPPORTUNITY]["threshold"])
            try:
                found = rule.opportunity(series, threshold)
            except rule.NotModelled as exc:
                not_modelled.append({"instrument_id": iid, "name": name, "reason": str(exc)})
                continue
            if found.triggers:
                single = fees.fee(instalment, stock=stock)
                plan_fee = fees.fee(instalment, savings_plan=True, stock=stock)
                last = series[-1]
                due[OPPORTUNITY].append(
                    (
                        max(found.below_high, found.below_mean),
                        {
                            "key": iid,
                            "name": name,
                            "as_of": day.isoformat(),
                            "threshold": str(threshold),
                            "triggers": list(found.triggers),
                            "price": plain(last[1]),
                            "price_day": last[0].isoformat(),
                            "high_52w": plain(found.high),
                            "high_52w_day": found.high_day.isoformat(),
                            "below_high": str(found.below_high),
                            "mean_200d": plain(found.mean),
                            "below_mean": str(found.below_mean),
                            "amount": str(round_cents(instalment)),
                            "fee_single": str(single),
                            "fee_plan": str(plan_fee),
                            "fee_extra": str(single - plan_fee),
                            "alternative": "do_nothing",
                        },
                    )
                )
    created: list[dict[str, Any]] = []
    for name, kind in KINDS.items():
        room = WEEKLY_LIMIT - _created_this_week(engine, pid, kind, today)
        for _, payload in sorted(due[name], key=lambda x: (-x[0], x[1]["key"])):
            if room <= 0:
                break
            if _blocked(status(engine, pid, today)["items"], kind, payload["key"]):
                continue
            if _insert(engine, pid, today, kind, payload):
                room -= 1
                created.append(status(engine, pid, today)["items"][0]["proposal"])
    return {**status(engine, pid, today), "created": created, "not_modelled": not_modelled}


def _ordinal(c: Any, pid: str, today: date) -> int:
    return int(
        c.execute(
            text(
                "SELECT COALESCE(MAX(ordinal),0)+1 FROM decision WHERE portfolio_id=:p AND day=:d"
            ),
            {"p": pid, "d": today.isoformat()},
        ).scalar_one()
    )


def _insert(engine: Engine, pid: str, today: date, kind: str, payload: dict[str, Any]) -> bool:
    from foliosimlab.decisions.records import DecisionRecord, insert_decisions

    with engine.connect() as c:
        c.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            open_one = c.execute(
                text(
                    "SELECT p.id FROM decision p WHERE p.portfolio_id=:p AND p.kind=:k "
                    "AND json_extract(p.payload,'$.key')=:key AND NOT EXISTS ("
                    "SELECT 1 FROM decision r WHERE r.portfolio_id=:p AND r.kind=:r "
                    "AND json_extract(r.payload,'$.proposal_id')=p.id)"
                ),
                {"p": pid, "k": kind, "r": RESPONSE, "key": payload["key"]},
            ).first()
            if open_one:
                c.rollback()
                return False
            insert_decisions(
                c,
                [
                    DecisionRecord(
                        str(uuid4()), pid, today, _ordinal(c, pid, today), kind, "advisory",
                        "proposed", payload=payload,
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
        raise ValueError("market_watch.invalid_response")
    with engine.connect() as c:
        c.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            row = c.execute(
                text(
                    "SELECT id FROM decision WHERE id=:id AND portfolio_id=:p "
                    "AND kind IN ('crisis_proposal','opportunity_proposal')"
                ),
                {"id": proposal_id, "p": pid},
            ).first()
            exists = c.execute(
                text(
                    "SELECT 1 FROM decision WHERE portfolio_id=:p AND kind=:k "
                    "AND json_extract(payload,'$.proposal_id')=:id"
                ),
                {"id": proposal_id, "p": pid, "k": RESPONSE},
            ).first()
            if row is None or exists:
                raise ValueError("market_watch.not_open")
            insert_decisions(
                c,
                [
                    DecisionRecord(
                        str(uuid4()), pid, today, _ordinal(c, pid, today), RESPONSE, "advisory",
                        action, payload={"proposal_id": proposal_id, "reason": reason.strip()},
                    )
                ],
            )  # fmt: skip
            c.commit()
        except BaseException:
            c.rollback()
            raise
    return status(engine, pid, today)
