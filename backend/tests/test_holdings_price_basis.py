"""Holdings and portfolio value of the last day rest on the same prices (#310).

The portfolio of ``test_booked_vorabpauschale.fund``: one synthetic equity ETF, 99.99 units,
no cash. At the close 150 of the last day: value 99.99 * 150 = 14998.50, weight 1, profit
14998.50 - 10000 cost = 4998.50.
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from test_booked_vorabpauschale import fund
from test_liquidation_price_basis import forget_basis
from test_sim import World, bars


def holding(path: Path) -> dict[str, Any]:
    client = TestClient(create_app(path))
    (row,) = client.get("/api/portfolios/p/holdings").json()
    assert isinstance(row, dict)
    return row


def total(path: Path) -> str:
    return str(TestClient(create_app(path)).get("/api/portfolios/p").json()["total_value"])


def at_150(path: Path) -> tuple[World, date]:
    w = fund(path)
    day = w.sim.last_day("p")
    assert day
    row = holding(path)
    assert (row["value"], row["weight"]) == (total(path), "1")
    return w, day


def test_golden_a_corrected_close_leaves_holdings_and_value_consistent(tmp_path: Path) -> None:
    w, day = at_150(tmp_path)
    before, value = holding(tmp_path), total(tmp_path)
    bars(w, "F", {day: "141"})
    assert holding(tmp_path) == before
    assert total(tmp_path) == value
    assert D(before["value"]) == D(value)
    assert D(before["pnl"]) == D(before["value"]) - D(before["cost"])
    assert before["price_status"] != "changed"


def test_without_stored_closes_the_difference_is_named(tmp_path: Path) -> None:
    w, day = at_150(tmp_path)
    forget_basis(w)
    value = total(tmp_path)
    bars(w, "F", {day: "141"})
    row = holding(tmp_path)
    assert row["price_status"] == "changed"
    assert (row["value"], row["weight"], row["pnl"]) == (None, None, None)
    assert total(tmp_path) == value
    assert row["quantity"] and row["cost"]


def test_position_figures_use_booked_close_and_previous_close(tmp_path: Path) -> None:
    w, day = at_150(tmp_path)
    row = holding(tmp_path)
    assert row["name"] == "F"
    assert D(row["price"]) == D("150")
    assert row["price_date"] == day.isoformat()
    assert row["price_age"] == 0
    assert D(row["day_change"]) == 0
    assert D(row["gain_percent"]) == D(row["pnl"]) / D(row["cost"])
    bars(w, "F", {day: "141"})
    after = holding(tmp_path)
    assert after["price"] == row["price"]
    assert after["day_change"] == row["day_change"]
