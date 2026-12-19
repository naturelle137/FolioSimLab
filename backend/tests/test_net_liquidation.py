"""The net liquidation value is what selling everything would pay out (#279).

The reference is the simulator really selling everything: a withdrawal too large to fund sells
every position through ``Simulator._sell`` and pays out all cash.
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.core.events import Sell, TaxPaid, TaxRefund, Withdrawal
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.sim.config import SimConfig, WithdrawalPlan
from foliosimlab.tax.fees import FeeProfile
from test_sim import NOW, World, bars, world

BUY, SALE = date(2024, 1, 2), date(2024, 3, 1)
FEES = FeeProfile("Flat 25", flat=D("25"))


def portfolio(w: World, pid: str, weights: dict[str, str], *, sell_all: bool) -> None:
    cfg = SimConfig(
        tuple(weights),
        BUY,
        D("10000"),
        strategy={"kind": "target_weights", "weights": weights},
        broker_profile="custom",
        fee_profile=FEES,
        withdrawal=WithdrawalPlan(D("1000000"), day=1, start="2024-03") if sell_all else None,
    )
    w.sim.create(pid, pid, cfg, NOW)
    w.sim.advance(pid)


def net_value(tmp_path: Path, pid: str) -> D:
    result = TestClient(create_app(tmp_path)).get(f"/api/portfolios/{pid}/performance").json()
    last = result["valuations"][-1]
    assert last["day"] == SALE.isoformat()
    return D(last["net_liquidation_value"])


def setup(tmp_path: Path, moves: dict[str, tuple[str, str]]) -> World:
    """``moves``: instrument -> (price at purchase, price at sale); ``E*`` is an equity ETF."""
    w = world(tmp_path, ())
    for iid, (before, after) in moves.items():
        fund = iid.startswith("E")
        w.ledger.add_instrument(
            Instrument(
                iid,
                InstrumentType.ETF if fund else InstrumentType.STOCK,
                "EUR",
                fund_type=FundType.EQUITY if fund else None,
            )
        )
        bars(w, iid, {BUY: before, SALE: after})
    return w


def test_golden_sell_fee_reduces_the_taxable_gain(tmp_path: Path) -> None:
    w = setup(tmp_path, {"S": ("10.00", "20.00")})
    portfolio(w, "p", {"S": "1"}, sell_all=False)
    # (10000 - fee 25) / 10 = 997.5 shares, at 20.00 = 19950.00. Gain (§ 20 Abs. 4 Satz 1 EStG):
    # 19950 - sell fee 25 - cost 10000 (incl. buy fee) = 9925; 2024 allowance 1000 (§ 20 Abs. 9):
    # base 8925, 25 % = 2231.25, solidarity 5.5 % = 122.72. 19950 - 25 - 2353.97 = 17571.03.
    assert net_value(tmp_path, "p") == D("17571.03")


@pytest.mark.parametrize(
    "moves,weights",
    [
        pytest.param({"S": ("10", "20")}, {"S": "1"}, id="stock"),
        pytest.param({"E": ("10", "20")}, {"E": "1"}, id="etf-teilfreistellung"),
        pytest.param({"S": ("10", "7")}, {"S": "1"}, id="loss"),
        pytest.param(
            {"S": ("10", "31.37"), "E": ("8", "13.03"), "T": ("12", "9.11")},
            {"S": "0.5", "E": "0.3", "T": "0.2"},
            id="several",
        ),
    ],
)
def test_equals_the_payout_of_a_real_complete_sale(
    tmp_path: Path, moves: dict[str, tuple[str, str]], weights: dict[str, str]
) -> None:
    w = setup(tmp_path, moves)
    portfolio(w, "held", weights, sell_all=False)
    portfolio(w, "sold", weights, sell_all=True)
    events = w.ledger.events("sold")
    assert w.ledger.state("sold").positions() == {}
    assert len([e for e in events if isinstance(e, Sell)]) == len(weights)
    taxed = any(isinstance(e, TaxPaid | TaxRefund) for e in events)
    assert taxed is (moves != {"S": ("10", "7")})
    paid = [e.amount.amount for e in events if isinstance(e, Withdrawal)]
    assert paid == [net_value(tmp_path, "held")]
