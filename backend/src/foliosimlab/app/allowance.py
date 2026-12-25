"""The Freistellungsauftrag confirmed per depot and year (#405), kept in the settings."""

from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy import Connection, Engine, text

SETTING = "allowance_confirmed"


def _read(c: Connection) -> dict[str, dict[str, str]]:
    row = c.execute(text("SELECT value FROM setting WHERE key=:k"), {"k": SETTING}).scalar()
    return json.loads(row) if row else {}


def confirmed(engine: Engine, portfolio_id: str) -> tuple[tuple[int, Decimal], ...]:
    """(year, EUR at this broker) of every confirmation of the depot, oldest year first."""
    with engine.connect() as c:
        values = _read(c).get(portfolio_id, {})
    return tuple(sorted((int(y), Decimal(a)) for y, a in values.items()))


def store(engine: Engine, portfolio_id: str, year: int, amount: Decimal) -> None:
    with engine.begin() as c:
        values = _read(c)
        values.setdefault(portfolio_id, {})[str(year)] = str(amount)
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": SETTING, "v": json.dumps(values, sort_keys=True)},
        )


def restore(engine: Engine, portfolio_id: str, values: dict[int, Decimal]) -> None:
    """Put the confirmations of a depot back (a change that could not be applied)."""
    with engine.begin() as c:
        everything = _read(c)
        everything[portfolio_id] = {str(y): str(a) for y, a in values.items()}
        c.execute(
            text("UPDATE setting SET value=:v WHERE key=:k"),
            {"k": SETTING, "v": json.dumps(everything, sort_keys=True)},
        )
