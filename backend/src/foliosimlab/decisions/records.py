"""Immutable decision records: what was proposed or planned, what happened, and why not.

One record per attempted order (strategy proposal, dividend reinvestment,
...). ``outcome`` is ``executed`` or ``rejected``; a rejection carries a
``reason_key`` (UI key ``sim.reason.<key>``). The record's id is referenced by
the ledger events it caused (``decision_id``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import Connection, Engine, text


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    id: str
    portfolio_id: str
    day: date
    ordinal: int
    kind: str  # proposal | dividend_reinvest | dividend
    strategy_ref: str
    outcome: str
    reason_key: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    config_version: int = 1  # strategy config version (``sim.versions``) it was made under


def insert_decisions(c: Connection, records: list[DecisionRecord]) -> None:
    for r in records:
        c.execute(
            text("INSERT INTO decision (id, portfolio_id, day, ordinal, kind, strategy_ref, "
                 "outcome, reason_key, payload, config_version) "
                 "VALUES (:id,:p,:day,:o,:k,:s,:out,:rk,:pl,:cv)"),
            {
                "id": r.id, "p": r.portfolio_id, "day": r.day.isoformat(), "o": r.ordinal,
                "k": r.kind, "s": r.strategy_ref, "out": r.outcome, "rk": r.reason_key,
                "pl": json.dumps(r.payload, sort_keys=True), "cv": r.config_version,
            },
        )  # fmt: skip


def list_decisions(
    engine: Engine, portfolio_id: str, day: date | None = None
) -> list[DecisionRecord]:
    sql = "SELECT * FROM decision WHERE portfolio_id=:p"
    params: dict[str, Any] = {"p": portfolio_id}
    if day is not None:
        sql += " AND day=:d"
        params["d"] = day.isoformat()
    with engine.connect() as c:
        rows = c.execute(text(sql + " ORDER BY day, ordinal"), params)
        return [
            DecisionRecord(
                r.id, r.portfolio_id, date.fromisoformat(r.day), r.ordinal, r.kind,
                r.strategy_ref, r.outcome, r.reason_key, json.loads(r.payload), r.config_version,
            )
            for r in rows
        ]  # fmt: skip
