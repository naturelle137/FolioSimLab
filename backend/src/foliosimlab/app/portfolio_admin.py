"""Type, name, archive state and deletion of portfolios (#359).

Deleting is the one place where ledger events leave the database. The events, decision records and
versions of the portfolio are protected by immutability triggers; the delete lifts those triggers
for the affected tables inside one transaction and restores them before it commits, so a failure
leaves everything as it was. A backup is taken first (the caller does that, see ``api``).
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import Connection, Engine, text

Kind = Literal["real", "simulation"]
KINDS: tuple[str, ...] = ("real", "simulation")

# Tables holding rows of one portfolio, children before parents (decision_explanation is keyed by
# decision id and handled separately).
_BY_PORTFOLIO = (
    "variant_decision",
    "variant_evaluation",
    "savings_expectation",
    "dividend_expectation",
    "savings_plan_version",
    "strategy_config_version",
    "sim_price_basis",
    "valuation_snapshot",
    "decision",
    "ledger_realised",
    "ledger_lot",
    "ledger_cash",
    "ledger_event",
    "sim_portfolio",
    "portfolio",
)
_ID_COLUMN = {"portfolio": "id"}
_PROTECTED = (*_BY_PORTFOLIO, "decision_explanation")


def default_kind(has_opening_positions: bool) -> Kind:
    """A taken-over depot is a real depot unless the user says otherwise."""
    return "real" if has_opening_positions else "simulation"


def kind_of(engine: Engine, portfolio_id: str) -> Kind:
    with engine.connect() as c:
        row = c.execute(
            text("SELECT kind FROM portfolio WHERE id=:p"), {"p": portfolio_id}
        ).scalar()
    return "real" if row == "real" else "simulation"


def auto_confirms_savings(engine: Engine, portfolio_id: str) -> bool:
    """Whether the depot books its savings-plan instalments at the simulated close (#381)."""
    with engine.connect() as c:
        return bool(
            c.execute(
                text("SELECT auto_confirm_savings FROM portfolio WHERE id=:p"), {"p": portfolio_id}
            ).scalar()
        )


def expects_savings(engine: Engine, portfolio_id: str) -> bool:
    """A real depot without auto-confirm: its instalments wait for the broker's execution."""
    return kind_of(engine, portfolio_id) == "real" and not auto_confirms_savings(
        engine, portfolio_id
    )


def is_archived(engine: Engine, portfolio_id: str) -> bool:
    with engine.connect() as c:
        return bool(
            c.execute(
                text("SELECT archived FROM portfolio WHERE id=:p"), {"p": portfolio_id}
            ).scalar()
        )


def exists(engine: Engine, portfolio_id: str) -> bool:
    with engine.connect() as c:
        return (
            c.execute(
                text("SELECT 1 FROM sim_portfolio WHERE portfolio_id=:p"), {"p": portfolio_id}
            ).first()
            is not None
        )


def update(
    engine: Engine,
    portfolio_id: str,
    *,
    name: str | None = None,
    kind: str | None = None,
    archived: bool | None = None,
    auto_confirm_savings: bool | None = None,
) -> None:
    sets: list[str] = []
    params: dict[str, object] = {"p": portfolio_id}
    if name is not None:
        sets.append("name=:n")
        params["n"] = name
    if kind is not None:
        sets.append("kind=:k")
        params["k"] = kind
    if archived is not None:
        sets.append("archived=:a")
        params["a"] = int(archived)
    if auto_confirm_savings is not None:
        sets.append("auto_confirm_savings=:ac")
        params["ac"] = int(auto_confirm_savings)
    if sets:
        with engine.begin() as c:
            c.execute(text(f"UPDATE portfolio SET {', '.join(sets)} WHERE id=:p"), params)  # noqa: S608


def active_ids(engine: Engine, *, shadows: bool = False) -> list[str]:
    """Simulated portfolios that are not archived, in id order (the daily run and messages).

    Shadow alternatives of a real depot (#367) are left out unless ``shadows``: only the daily
    run advances them; overviews and messages are about the depots themselves.
    """
    with engine.connect() as c:
        return [
            r[0]
            for r in c.execute(
                text(
                    "SELECT s.portfolio_id FROM sim_portfolio s "
                    "JOIN portfolio p ON p.id=s.portfolio_id "
                    "WHERE p.archived=0 "
                    + (
                        ""
                        if shadows
                        else "AND s.portfolio_id NOT IN (SELECT shadow_id FROM portfolio_shadow) "
                    )
                    + "ORDER BY 1"
                )
            )
        ]


def is_shadow(engine: Engine, portfolio_id: str) -> bool:
    return shadow_of(engine, portfolio_id) is not None


def shadow_of(engine: Engine, portfolio_id: str) -> str | None:
    """The depot a portfolio runs alongside, or ``None`` if it is not a shadow."""
    with engine.connect() as c:
        return c.execute(
            text("SELECT source_id FROM portfolio_shadow WHERE shadow_id=:p"), {"p": portfolio_id}
        ).scalar()


def shadow_ids_of(engine: Engine, portfolio_id: str) -> list[str]:
    """The shadows of a depot, oldest first."""
    with engine.connect() as c:
        return [
            r[0]
            for r in c.execute(
                text(
                    "SELECT shadow_id FROM portfolio_shadow WHERE source_id=:p "
                    "ORDER BY created_at, shadow_id"
                ),
                {"p": portfolio_id},
            )
        ]


def _delete(c: Connection, portfolio_id: str) -> None:
    _wipe(c, portfolio_id, _BY_PORTFOLIO)


def _wipe(c: Connection, portfolio_id: str, tables: tuple[str, ...]) -> None:
    c.execute(text("DELETE FROM valuation_snapshot WHERE portfolio_id=:p"), {"p": portfolio_id})
    # DML above opened the transaction: the DDL below is rolled back with it on failure.
    marks = ",".join(f"'{t}'" for t in _PROTECTED)
    triggers = c.execute(
        text(f"SELECT name, sql FROM sqlite_master WHERE type='trigger' AND tbl_name IN ({marks})")  # noqa: S608
    ).all()
    for name, _sql in triggers:
        c.execute(text(f'DROP TRIGGER "{name}"'))
    p = {"p": portfolio_id}
    c.execute(
        text(
            "DELETE FROM decision_explanation WHERE decision_id IN "
            "(SELECT id FROM decision WHERE portfolio_id=:p)"
        ),
        p,
    )
    c.execute(
        text(
            "DELETE FROM variant_decision WHERE evaluation_id IN "
            "(SELECT id FROM variant_evaluation WHERE portfolio_id=:p)"
        ),
        p,
    )
    for table in tables:
        col = _ID_COLUMN.get(table, "portfolio_id")
        c.execute(text(f"DELETE FROM {table} WHERE {col}=:p"), p)  # noqa: S608
    for _name, sql in triggers:
        c.exec_driver_sql(sql)


# Derived state of a simulation (its run), not its creation: a replay from day one rebuilds it.
_RUN = (
    "variant_decision",
    "variant_evaluation",
    "sim_price_basis",
    "valuation_snapshot",
    "decision",
    "ledger_realised",
    "ledger_lot",
    "ledger_cash",
    "ledger_event",
)
# Keys the first ``advance`` stores in the config of a simulation (``sim.engine``); a new run
# stores the current ones.
_RUN_KEYS = ("split_rules_from", "credit_rules_from", "late_actions_from", "order_rules_from",
             "split_totals_from", "sale_rules_from")  # fmt: skip


def reset_run(engine: Engine, portfolio_id: str) -> None:
    """Throw away the run of a simulation (events, decisions, valuations), keep its creation
    (portfolio, config, strategy and plan versions): the next ``advance`` simulates it again from
    its start day. Used for shadows whose inputs changed in the past (#392)."""
    with engine.begin() as c:
        _wipe(c, portfolio_id, _RUN)
        for key in _RUN_KEYS:
            c.execute(
                text(
                    "UPDATE sim_portfolio SET config=json_remove(config, :k) WHERE portfolio_id=:p"
                ),
                {"k": f"$.{key}", "p": portfolio_id},
            )
        c.execute(text("UPDATE sim_portfolio SET last_day=NULL WHERE portfolio_id=:p"),
                  {"p": portfolio_id})  # fmt: skip


def delete(engine: Engine, portfolio_id: str) -> None:
    """Delete a portfolio; the shadows of a depot go with it, a shadow leaves its link."""
    shadows = shadow_ids_of(engine, portfolio_id)
    with engine.begin() as c:
        for shadow in shadows:
            _delete(c, shadow)
        c.execute(
            text("DELETE FROM portfolio_shadow WHERE source_id=:p OR shadow_id=:p"),
            {"p": portfolio_id},
        )
        _delete(c, portfolio_id)
