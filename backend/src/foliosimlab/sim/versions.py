"""Immutable strategy configuration versions per portfolio.

A version bundles the strategy spec and the hard guardrails (plus the minimum net
amount for a dividend reinvestment, ``reinvest_min_amount``), with the first
simulation day it applies to (``effective_from``) and a reason. Version 1 is
the creation config. A change appends a new version effective from the next
simulation step (the day after the portfolio's ``last_day``, or the start date
before the first run), so already simulated days are never re-interpreted.
The engine picks, per day, the latest version with ``effective_from <= day``;
replay is therefore deterministic. Rows are protected by DB triggers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, Engine, text

from foliosimlab.sim.config import GUARDRAIL_FIELDS, SavingsPlan, SimConfig

REINVEST_MIN = "reinvest_min_amount"  # versioned with the guardrails; rows before #342 lack it


@dataclass(frozen=True, slots=True)
class ConfigVersion:
    version: int
    effective_from: date
    created_at: str
    reason: str
    strategy: dict[str, Any]
    guardrails: dict[str, str | None]

    def apply(self, base: SimConfig) -> SimConfig:
        """``base`` with this version's strategy and guardrails (validated by ``SimConfig``)."""
        guards: dict[str, Any] = {n: None if (v := self.guardrails.get(n)) is None else Decimal(v)
                  for n in GUARDRAIL_FIELDS}  # fmt: skip
        minimum = self.guardrails.get(REINVEST_MIN)  # absent in versions made before #342
        guards[REINVEST_MIN] = None if minimum is None else Decimal(minimum)
        return replace(base, strategy=dict(self.strategy), **guards)


def guardrails_of(cfg: SimConfig) -> dict[str, str | None]:
    """Guardrails as canonical decimal strings, so equal values compare equal."""
    return {n: None if (v := getattr(cfg, n)) is None else format(v.normalize(), "f")
            for n in (*GUARDRAIL_FIELDS, REINVEST_MIN)}  # fmt: skip


def insert_initial(c: Connection, portfolio_id: str, cfg: SimConfig, created_at: datetime) -> None:
    _insert(c, portfolio_id, 1, cfg.start_date, created_at, "initial", cfg.strategy,
            guardrails_of(cfg))  # fmt: skip


def _insert(
    c: Connection, pid: str, version: int, effective: date, created_at: datetime, reason: str,
    strategy: dict[str, Any], guardrails: dict[str, str | None],
) -> None:  # fmt: skip
    c.execute(
        text("INSERT INTO strategy_config_version VALUES (:p,:v,:e,:c,:r,:s,:g)"),
        {"p": pid, "v": version, "e": effective.isoformat(), "c": created_at.isoformat(),
         "r": reason, "s": json.dumps(strategy, sort_keys=True),
         "g": json.dumps(guardrails, sort_keys=True)},
    )  # fmt: skip


def list_versions(engine: Engine, portfolio_id: str) -> list[ConfigVersion]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT * FROM strategy_config_version WHERE portfolio_id=:p ORDER BY version"),
            {"p": portfolio_id},
        ).all()
    return [
        ConfigVersion(r.version, date.fromisoformat(r.effective_from), r.created_at, r.reason,
                      json.loads(r.strategy),
                      {REINVEST_MIN: None, **json.loads(r.guardrails)})
        for r in rows
    ]  # fmt: skip


def version_for(versions: list[ConfigVersion], day: date) -> ConfigVersion:
    """The version in force on ``day``: the latest one effective on or before it."""
    return max((v for v in versions if v.effective_from <= day), key=lambda v: v.version)


def add_version(
    engine: Engine, portfolio_id: str, effective_from: date, reason: str,
    strategy: dict[str, Any], guardrails: dict[str, str | None],
    created_at: datetime | None = None, conn: Connection | None = None,
) -> ConfigVersion:  # fmt: skip
    """Append a version. With ``conn`` the caller's transaction is used (and committed by it)."""
    if conn is None:
        with engine.begin() as c:  # one transaction: the number is allocated and stored together
            return add_version(engine, portfolio_id, effective_from, reason, strategy,
                               guardrails, created_at, c)  # fmt: skip
    n = conn.execute(
        text("SELECT COALESCE(MAX(version),0) FROM strategy_config_version "
             "WHERE portfolio_id=:p"),
        {"p": portfolio_id},
    ).scalar_one() + 1  # fmt: skip
    now = created_at or datetime.now(UTC)
    _insert(conn, portfolio_id, n, effective_from, now, reason, strategy, guardrails)
    return ConfigVersion(n, effective_from, now.isoformat(), reason, strategy, guardrails)


def diff(old: ConfigVersion, new: ConfigVersion) -> list[dict[str, Any]]:
    """Changed parameters between two versions as ``{section, key, old, new}`` (None: unset)."""
    out: list[dict[str, Any]] = []
    for section, a, b in (("strategy", old.strategy, new.strategy),
                          ("guardrails", old.guardrails, new.guardrails)):  # fmt: skip
        for key in sorted(a.keys() | b.keys()):
            if a.get(key) != b.get(key):
                out.append({"section": section, "key": key, "old": a.get(key), "new": b.get(key)})
    return out


@dataclass(frozen=True, slots=True)
class PlanVersion:
    """The savings plans in force from ``effective_from``; an empty tuple stops saving.

    Versions are separate from the strategy versions: the plans are the investor's cashflows,
    which a counterfactual strategy keeps. A portfolio without any version saves by its
    creation config's ``savings_amount``.
    """

    version: int
    effective_from: date
    created_at: str
    reason: str
    plans: tuple[SavingsPlan, ...]


def list_plan_versions(engine: Engine, portfolio_id: str) -> list[PlanVersion]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT * FROM savings_plan_version WHERE portfolio_id=:p ORDER BY version"),
            {"p": portfolio_id},
        ).all()
    return [
        PlanVersion(r.version, date.fromisoformat(r.effective_from), r.created_at, r.reason,
                    tuple(SavingsPlan.from_dict(p) for p in json.loads(r.plans)))
        for r in rows
    ]  # fmt: skip


def plan_version_for(versions: list[PlanVersion], day: date) -> PlanVersion | None:
    """The plans in force on ``day``; ``None``: none yet (the creation config applies)."""
    return max(
        (v for v in versions if v.effective_from <= day), key=lambda v: v.version, default=None
    )


def plan_instruments(versions: list[PlanVersion]) -> dict[str, date]:
    """Each instrument any version buys, with the first day it may be bought."""
    out: dict[str, date] = {}
    for v in versions:
        for p in v.plans:
            out[p.instrument_id] = min(v.effective_from, out.get(p.instrument_id, date.max))
    return out


def add_plan_version(
    engine: Engine, portfolio_id: str, effective_from: date, reason: str,
    plans: tuple[SavingsPlan, ...], created_at: datetime | None = None,
) -> PlanVersion:  # fmt: skip
    now = created_at or datetime.now(UTC)
    with engine.begin() as c:  # one transaction: the number is allocated and stored together
        n = c.execute(
            text("SELECT COALESCE(MAX(version),0) FROM savings_plan_version WHERE portfolio_id=:p"),
            {"p": portfolio_id},
        ).scalar_one() + 1  # fmt: skip
        c.execute(
            text("INSERT INTO savings_plan_version VALUES (:p,:v,:e,:c,:r,:s)"),
            {"p": portfolio_id, "v": n, "e": effective_from.isoformat(), "c": now.isoformat(),
             "r": reason, "s": json.dumps([p.to_dict() for p in plans], sort_keys=True)},
        )  # fmt: skip
    return PlanVersion(n, effective_from, now.isoformat(), reason, plans)
