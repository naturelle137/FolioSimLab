"""Dividend reinvestment only at or above a minimum net amount (#342).

Hand-computed: 1500 EUR at 10 with a 1.00 fee buy (1500 - 1) / 10 = 149.9 shares; the 0.50
dividend per share is 149.9 * 0.50 = 74.95 EUR net (below the allowance, so no tax).
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.core.events import Withdrawal
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import DividendMode, SimConfig
from foliosimlab.sim.versions import REINVEST_MIN, add_version, guardrails_of, list_versions
from test_sim import NOW, World, action, bars, world

STRATEGY = {"kind": "target_weights", "weights": {"S": "1"}}


def run(tmp_path: Path, minimum: str | None) -> tuple[World, list[Any]]:
    w = world(tmp_path)
    bars(w, "S", {date(2021, 1, 4): "10.00", date(2021, 2, 4): "10.00"})
    action(w, "S", date(2021, 2, 4), CorporateActionKind.DIVIDEND, "0.50")
    cfg = SimConfig(
        ("S",), date(2021, 1, 1), D("1500"), strategy=STRATEGY,
        reinvest_min_amount=None if minimum is None else D(minimum),
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    return w, [d for d in list_decisions(w.engine, "p") if d.kind == "dividend"]


def paid_out(w: World) -> D:
    return sum((e.amount.amount for e in w.ledger.events("p") if isinstance(e, Withdrawal)), D(0))


@pytest.mark.parametrize(
    ("minimum", "reinvested"),
    [
        (None, True),  # no minimum: as before
        ("74.96", False),  # one cent above the net amount: paid out
        ("74.95", True),  # exactly the net amount: reinvested
        ("74.94", True),
    ],
)
def test_threshold_boundary(tmp_path: Path, minimum: str | None, reinvested: bool) -> None:
    w, (dec,) = run(tmp_path, minimum)
    shares = w.ledger.state("p").positions()["S"]
    if reinvested:
        # fee 1.00: 73.95 / 10 = 7.395 shares
        assert (paid_out(w), shares) == (D(0), D("157.295"))
        assert dec.payload["reinvest"] == "74.95" and dec.payload["payout"] == "0.00"
    else:
        assert (paid_out(w), shares) == (D("74.95"), D("149.9"))
        assert dec.payload["reinvest"] == "0.00" and dec.payload["payout"] == "74.95"
    if minimum is None:
        assert "rule" not in dec.payload
    else:
        assert dec.payload["rule"] == ("minimum_reached" if reinvested else "below_minimum")
        assert dec.payload["reinvest_min_amount"] == minimum
    assert dec.payload["net_after_tax"] == "74.95"
    assert not any(d.outcome == "rejected" for d in list_decisions(w.engine, "p"))
    assert w.ledger.rebuild("p").to_dict() == w.ledger.state("p").to_dict()


@pytest.mark.parametrize(("minimum", "rule"), [("1683.62", "minimum_reached"),
                                               ("1683.63", "below_minimum")])  # fmt: skip
def test_minimum_compares_the_net_amount_after_tax(tmp_path: Path, minimum: str, rule: str) -> None:
    """(10000 - 1) / 10 = 999.9 sh; gross 999.9 * 2.00 = 1999.80, base 1198.80 after the 2021
    allowance of 801 EUR (§ 20 Abs. 9 EStG); KapESt 25 % = 299.70, Soli 5.5 % = 16.4835 -> 16.48;
    net 1999.80 - 316.18 = 1683.62. The gross would pass both minimums; only the net decides."""
    w = world(tmp_path)
    bars(w, "S", {date(2021, 1, 4): "10.00", date(2021, 2, 4): "10.00"})
    action(w, "S", date(2021, 2, 4), CorporateActionKind.DIVIDEND, "2.00")
    cfg = SimConfig(
        ("S",), date(2021, 1, 1), D("10000"), strategy=STRATEGY, reinvest_min_amount=D(minimum)
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    w.sim.advance("p")
    (dec,) = [d for d in list_decisions(w.engine, "p") if d.kind == "dividend"]
    assert (dec.payload["gross"], dec.payload["net_after_tax"]) == ("1999.80", "1683.62")
    assert dec.payload["rule"] == rule


def test_new_version_applies_from_the_next_step_and_replays(tmp_path: Path) -> None:
    w = world(tmp_path)
    bars(w, "S", {date(2021, m, 4): "10.00" for m in range(1, 9)})
    for m in (2, 6):
        action(w, "S", date(2021, m, 4), CorporateActionKind.DIVIDEND, "0.50")
    w.sim.create("p", "t", SimConfig(("S",), date(2021, 1, 1), D("1500"), strategy=STRATEGY), NOW)
    w.sim.advance("p", date(2021, 3, 31))  # first dividend reinvested: no minimum yet
    cfg = w.sim.config("p")
    new = SimConfig.from_dict({**cfg.to_dict(), REINVEST_MIN: "100.00"})
    add_version(w.engine, "p", date(2021, 4, 1), "minimum", cfg.strategy, guardrails_of(new))
    w.sim.advance("p")
    divs = [d for d in list_decisions(w.engine, "p") if d.kind == "dividend"]
    assert [(d.config_version, d.payload.get("rule")) for d in divs] == [
        (1, None),
        (2, "below_minimum"),
    ]
    assert divs[1].payload["payout"] != "0.00" and divs[1].payload["reinvest"] == "0.00"
    assert [v.guardrails[REINVEST_MIN] for v in list_versions(w.engine, "p")] == [None, "100"]
    assert w.sim.config("p").reinvest_min_amount == D("100")
    assert w.ledger.rebuild("p").to_dict() == w.ledger.state("p").to_dict()


def test_config_roundtrip_and_validation() -> None:
    base: dict[str, Any] = {"instruments": ("S",), "start_date": date(2021, 1, 1),
                            "start_capital": D("1")}  # fmt: skip
    cfg = SimConfig(**base, reinvest_min_amount=D("75"))
    assert SimConfig.from_dict(cfg.to_dict()) == cfg
    assert "reinvest_min_amount" not in SimConfig(**base).to_dict()  # old hashes stay
    for bad in ("0", "-1", "75.005"):
        with pytest.raises(ValueError, match="reinvest_min_amount"):
            SimConfig(**base, reinvest_min_amount=D(bad))
    for mode in (DividendMode.PAYOUT, DividendMode.SPLIT):
        with pytest.raises(ValueError, match="needs dividend_mode reinvest"):
            SimConfig(**base, dividend_mode=mode, reinvest_min_amount=D("75"))


def config(**extra: Any) -> dict[str, Any]:
    return {"name": "p", "config": {
        "instruments": ["S"], "start_date": "2021-01-01", "start_capital": "1000",
        "strategy": {"kind": "hold"}, **extra,
    }}  # fmt: skip


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    from foliosimlab.data.instruments import Instrument, InstrumentMaster
    from foliosimlab.data.ports import InstrumentType

    app = create_app(tmp_path)
    InstrumentMaster(app.state.engine).upsert(Instrument("S", "S", "EUR", InstrumentType.EQUITY))
    return TestClient(app)


def test_api_creates_and_versions_the_minimum(client: TestClient) -> None:
    r = client.post("/api/portfolios", json=config(reinvest_min_amount="75.00"))
    assert r.status_code == 201, r.text
    pid = r.json()["portfolio_id"]
    url = f"/api/portfolios/{pid}/strategy-versions"
    (v1,) = client.get(url).json()
    assert v1["guardrails"][REINVEST_MIN] == "75"
    # guardrails sent without the minimum keep it
    r = client.post(url, json={"reason": "x", "guardrails": {"max_position_weight": "0.5"}})
    assert r.status_code == 201, r.text
    assert r.json()["guardrails"][REINVEST_MIN] == "75"
    r = client.post(url, json={"reason": "x", "guardrails": {REINVEST_MIN: "100"}})
    assert r.status_code == 201 and r.json()["guardrails"][REINVEST_MIN] == "100"
    assert r.json()["guardrails"]["max_position_weight"] is None
    changes = client.get(f"{url}/diff", params={"to": 3, "base": 1}).json()
    assert changes == [{"section": "guardrails", "key": REINVEST_MIN, "old": "75", "new": "100"}]
    r = client.post(url, json={"reason": "x", "guardrails": {REINVEST_MIN: None}})
    assert r.status_code == 201 and r.json()["guardrails"][REINVEST_MIN] is None
    r = client.post(url, json={"reason": "x", "guardrails": {REINVEST_MIN: None}})
    assert (r.status_code, r.json()["detail"]) == (422, "sim.config_unchanged")


def test_api_refuses_the_minimum_without_reinvest_mode(client: TestClient) -> None:
    for extra in ({"dividend_mode": "payout"}, {"dividend_mode": "split", "reinvest_share": "0.5"}):
        r = client.post("/api/portfolios", json=config(reinvest_min_amount="75", **extra))
        assert r.status_code == 422 and r.json()["detail"].startswith("sim.invalid_config")
    r = client.post("/api/portfolios", json=config(reinvest_min_amount="0"))
    assert r.status_code == 422
    pid = client.post("/api/portfolios", json=config(dividend_mode="payout")).json()["portfolio_id"]
    r = client.post(f"/api/portfolios/{pid}/strategy-versions",
                    json={"reason": "x", "guardrails": {REINVEST_MIN: "75"}})  # fmt: skip
    assert r.status_code == 422 and r.json()["detail"].startswith("sim.invalid_config")
