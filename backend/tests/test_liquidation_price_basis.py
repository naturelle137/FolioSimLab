"""Market value and net liquidation value of a day rest on the same prices (#309).

Synthetic equity ETF, no Sparer-Pauschbetrag (``test_booked_vorabpauschale.fund``): 99.99 units
bought on 2023-12-01 at 100 plus 1 EUR fee (cost 10,000). On 2024-12-31 at 150:

proceeds 99.99 * 150 = 14998.50; gain 14998.50 - 1 (sell fee, § 20 Abs. 4 Satz 1 EStG)
- 10000 - 8.33 (Vorabpauschale 2023, § 19 Abs. 1 InvStG) = 4989.17; 30 % Teilfreistellung
(§ 20 InvStG) leaves 3492.42; KapESt 25 % = 873.10, Soli 5.5 % = 48.02.
Net: 14998.50 - 1 - 873.10 - 48.02 = 14076.38.
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.server import create_app
from foliosimlab.data.ports import CorporateActionKind
from test_booked_vorabpauschale import fund
from test_sim import World, action, bars

DAY = date(2024, 12, 31)
LAST = date(2025, 1, 2)
CHANGED = "performance.liquidation_price_changed"


def rows(path: Path, *, net_values: bool = True) -> dict[str, dict[str, Any]]:
    got = TestClient(create_app(path)).get(
        "/api/portfolios/p/performance", params={"net_values": net_values}
    )
    return {v["day"]: v for v in got.json()["valuations"]}


def forget_basis(w: World) -> None:
    """A portfolio simulated before v1.1.7 stored no closes."""
    with w.engine.begin() as c:
        c.execute(text("DELETE FROM sim_price_basis"))


def test_golden_a_corrected_close_leaves_all_figures_on_one_price(tmp_path: Path) -> None:
    w = fund(tmp_path)
    before = rows(tmp_path)
    row = before[DAY.isoformat()]
    assert (row["market_value"], row["net_liquidation_value"]) == ("14998.50", "14076.38")
    bars(w, "F", {DAY: "141"})
    assert rows(tmp_path) == before
    w.sim.advance("p")  # no new day, nothing booked: the day keeps its price
    assert rows(tmp_path) == before


def test_a_day_revalued_by_a_late_booking_uses_that_runs_price(tmp_path: Path) -> None:
    w = fund(tmp_path)
    bars(w, "F", {LAST: "141"})
    action(w, "F", LAST, CorporateActionKind.DIVIDEND, "1")
    w.sim.advance("p")  # no new day: books the dividend and revalues the last one
    row = rows(tmp_path)[LAST.isoformat()]
    held = w.ledger.state("p").positions()["F"]  # the dividend bought further units
    assert held > D("99.99")
    assert D(row["market_value"]) == (held * 141).quantize(D("0.01"))
    assert CHANGED not in row["flags"]
    assert D(row["net_liquidation_value"]) < D(row["value"])
    bars(w, "F", {LAST: "120"})
    assert rows(tmp_path)[LAST.isoformat()] == row


@pytest.mark.parametrize("net_values", [True, False])
def test_without_stored_closes_no_two_prices_are_mixed(tmp_path: Path, net_values: bool) -> None:
    w = fund(tmp_path)
    forget_basis(w)
    before = rows(tmp_path, net_values=net_values)
    assert CHANGED not in before[DAY.isoformat()]["flags"]
    bars(w, "F", {DAY: "141"})
    after = rows(tmp_path, net_values=net_values)
    row = after.pop(DAY.isoformat())
    assert row["flags"] == [CHANGED]
    assert row.get("net_liquidation_value") is None
    assert row["market_value"] == "14998.50"
    del before[DAY.isoformat()]
    assert after == before  # the other days keep their figures
