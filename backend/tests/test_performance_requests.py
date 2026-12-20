"""Cheap performance answers for the UI, comparison and projection (#284).

The reference is always the full answer: the cheap ones may leave work out, not change results.
"""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.api import performance as api
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.sim.config import SimConfig
from foliosimlab.tax.engine import TaxEngine, TaxNotModelled
from test_sim import NOW, bars, world

# Monthly days across the 2018 fund tax reform, several Vorabpauschalen and tax years.
DAYS = sorted(
    [date(y, m, 4) for y in range(2016, 2025) for m in range(1, 13)]
    # year-start and year-end prices of the Vorabpauschale (§ 18 InvStG)
    + [date(y, m, d) for y in range(2016, 2025) for m, d in ((1, 2), (12, 30))]
)
NET = "net_liquidation_value"


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    path: Path = tmp_path_factory.mktemp("requests")
    w = world(path, ())
    for iid, kind, fund in (
        ("S", InstrumentType.STOCK, None),
        ("E", InstrumentType.ETF, FundType.EQUITY),
        ("U", InstrumentType.ETF, None),  # unknown fund type
    ):
        w.ledger.add_instrument(Instrument(iid, kind, "EUR", fund_type=fund))
        days = DAYS
        if iid == "U":  # a late start, and one month without a bar: a stale price
            days = [d for d in DAYS[8:] if d != date(2020, 5, 4)]
        bars(w, iid, {d: str(D(10) + D(n) / 10) for n, d in enumerate(days)})
        if iid == "U":
            bars(w, iid, {date(2020, 5, 4) - timedelta(days=3): "15"})
    # Daily benchmark: the monthly history above is too short for a projection on its own.
    bars(w, "B", {DAYS[0] + timedelta(days=n): str(100 + n % 7) for n in range(400)})
    for pid, ids in (("p", ("S", "E", "U")), ("q", ("S", "E"))):
        cfg = SimConfig(
            ids, DAYS[0], D("20000"), D("200"), 1,
            strategy={"kind": "target_weights", "weights": {i: str(D(1) / len(ids)) if len(ids) == 2
                                                            else "0.3" for i in ids}},
        )  # fmt: skip
        w.sim.create(pid, pid, cfg, NOW)
        w.sim.advance(pid)
    return TestClient(create_app(path))


def get(client: TestClient, url: str) -> Any:
    response = client.get(url)
    assert response.status_code == 200
    return response.json()


def without_net(body: dict[str, Any]) -> dict[str, Any]:
    days = [{k: x for k, x in v.items() if k != NET} for v in body["valuations"]]
    return {**body, "valuations": days}


def count(monkeypatch: pytest.MonkeyPatch, name: str) -> list[int]:
    calls: list[int] = []
    original = getattr(TaxEngine, name)

    def counted(self: TaxEngine, *args: Any) -> Any:
        calls.append(1)
        return original(self, *args)

    monkeypatch.setattr(TaxEngine, name, counted)
    return calls


def test_without_net_values_keeps_every_notice(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    full = get(client, "/api/portfolios/p/performance")
    assert all(NET in v for v in full["valuations"])
    flags = {f for v in full["valuations"] for f in v["flags"]}
    assert {
        "pre_2018_fund_taxation_not_modelled",
        "fund_type_unknown_no_teilfreistellung",
        "performance.price_stale",
    } <= flags
    trials = count(monkeypatch, "fork")
    cheap = get(client, "/api/portfolios/p/performance?net_values=false")
    assert cheap == without_net(full)
    # One trial sale per combination of tax year, holdings and notices instead of one per day.
    assert 0 < len(trials) < len(full["valuations"]) / 4


def test_a_sale_that_cannot_be_taxed_is_still_reported(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = TaxEngine.process

    def refuse(self: TaxEngine, event: Any) -> Any:
        if type(event).__name__ == "Sell" and event.instrument_id == "U":
            raise TaxNotModelled("synthetic")
        return original(self, event)

    monkeypatch.setattr(TaxEngine, "process", refuse)
    full = get(client, "/api/portfolios/p/performance")
    assert any("performance.liquidation_not_modelled" in v["flags"] for v in full["valuations"])
    assert get(client, "/api/portfolios/p/performance?net_values=false") == without_net(full)


def requests(client: TestClient) -> list[Any]:
    body = {"target": "100000", "years": 5, "paths": 100, "benchmark": "B"}
    projections = [
        client.post("/api/portfolios/p/projection", json={**body, **extra}).json()
        for extra in ({}, {"monthly_withdrawal": "100", "tax_model": "gain_share"})
    ]
    assert [p["status"] for p in projections] == ["ok", "ok"]
    return [get(client, "/api/compare?ids=p,q"), *projections]


def test_compare_and_projection_process_no_hypothetical_sale(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = api.performance

    def with_net_values(*args: Any) -> Any:  # as before: the full answer behind every request
        return original(args[0], args[1], args[2], args[3], "values")

    with monkeypatch.context() as before:
        before.setattr(api, "performance", with_net_values)
        expected = requests(client)
    forks, events = count(monkeypatch, "fork"), count(monkeypatch, "process")
    assert requests(client) == expected
    get(client, "/api/compare?ids=p,q&details=true")
    assert forks == events == []


def test_compare_details_are_those_of_each_portfolio(client: TestClient) -> None:
    plain = get(client, "/api/compare?ids=p,q")["portfolios"]
    assert [set(p) for p in plain] == [{"portfolio_id", "series"}] * 2
    detailed = get(client, "/api/compare?ids=p,q&details=true")["portfolios"]
    for short, full in zip(plain, detailed, strict=True):
        own = get(client, f"/api/portfolios/{full['portfolio_id']}/performance")
        assert full == {**short, "metrics": own["metrics"], "split_closed_day_valuations": []}
