"""Strategies that could not work as written are rejected at input, never for stored ones (#200)."""

import re
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.counterfactual import Alternative, CounterfactualError, run_counterfactual
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.versions import list_versions
from foliosimlab.strategy.factory import KINDS, parse_strategy_yaml
from foliosimlab.strategy.variants import VariantError, expand_grid
from test_sim import NOW, snapshot, world

DOCS = Path(__file__).parents[2] / "docs" / "strategies.md"
HELD = ["EUR1", "EUR3"]  # EUR2 and USD1 are known but not in the portfolio
CRISIS = {"benchmark_drawdown": {"act": "0.3"}}


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path)
    docs_ids = ("WORLD_ETF", "STOCK_A", "STOCK_B", "STOCK_C", "STOCK_D")
    for iid in ("EUR1", "EUR2", "EUR3", "USD1", *docs_ids):
        currency = "USD" if iid == "USD1" else "EUR"
        InstrumentMaster(app.state.engine).upsert(
            MasterInstrument(iid, iid, currency, DataType.EQUITY)
        )
    return TestClient(app)


def valid(kind: str) -> dict[str, Any]:
    params: dict[str, dict[str, Any]] = {
        "hold": {},
        "target_weights": {"weights": {"EUR1": "0.5", "EUR3": "0.5"}},
        "switch": {"weights": {"EUR1": "0.5", "EUR3": "0.5"}},
        "rebalance": {"weights": {"EUR1": "0.5", "EUR3": "0.5"}},
        "passive": {"instrument": "EUR1"},
        "core_satellite": {"core": "EUR1", "satellites": ["EUR3"], "core_weight": "0.8"},
        "hybrid": {"core": "EUR1", "universe": ["EUR3"], "holdings": 1},
    }
    return {"version": 1, "kind": kind, **params[kind]}


def outside(iid: str) -> str:
    return f"sim.instrument_not_in_portfolio:{iid}"


# (strategy, expected detail)
BAD: list[tuple[dict[str, Any], str]] = []
for _iid in ("TYPO", "EUR2"):
    BAD += [
        ({"kind": "passive", "instrument": _iid}, outside(_iid)),
        ({"kind": "target_weights", "weights": {"EUR1": "0.5", _iid: "0.5"}}, outside(_iid)),
        (valid("core_satellite") | {"core": _iid}, outside(_iid)),
        (valid("core_satellite") | {"satellites": [_iid]}, outside(_iid)),
        (valid("hybrid") | {"core": _iid}, outside(_iid)),
        (valid("hybrid") | {"universe": [_iid]}, outside(_iid)),
    ]
for _kind in KINDS:
    BAD += [
        (
            valid(_kind) | {"crisis": {"benchmark": "TYPO", **CRISIS}},
            "sim.instrument_unknown:TYPO",
        ),
        (
            valid(_kind) | {"bogus": 1},
            f"sim.invalid_config:unknown strategy parameter 'bogus' for kind '{_kind}'",
        ),
    ]
for _kind, _key in (("passive", "instrument"), ("core_satellite", "core"), ("hybrid", "core")):
    for _value in (None, [], ["EUR1"]):  # ``None`` is also an empty YAML line
        BAD.append(
            (
                valid(_kind) | {_key: _value},
                f"sim.invalid_config:{_key} must name an instrument",
            )
        )
BAD += [
    (
        valid("hybrid") | {"min_advantge": "0.2"},
        "sim.invalid_config:unknown strategy parameter 'min_advantge' for kind 'hybrid'",
    ),
    (
        valid("hold") | {"instrument": "EUR1"},  # another kind's key
        "sim.invalid_config:unknown strategy parameter 'instrument' for kind 'hold'",
    ),
    (valid("hybrid") | {"universe": "EUR3"}, "sim.invalid_config:universe must be a list"),
    # the foreign-currency code takes precedence
    ({"kind": "passive", "instrument": "USD1"}, "sim.currency_not_modelled:USD1"),
]


def body(strategy: dict[str, Any], as_yaml: bool) -> dict[str, Any]:
    config: dict[str, Any] = {
        "instruments": HELD,
        "start_date": "2020-01-01",
        "start_capital": "1000",
    }
    if as_yaml:
        config["strategy_yaml"] = yaml.safe_dump({"version": 1, **strategy})
    else:
        config["strategy"] = strategy
    return {"name": "T", "config": config}


def assert_nothing_written(client: TestClient) -> None:
    app: Any = client.app
    assert client.get("/api/portfolios").json() == []
    assert app.state.jobs.by_id == {}
    with app.state.engine.connect() as c:
        for table in ("instrument", "portfolio", "ledger_event", "strategy_config_version"):
            assert c.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() == 0, table


@pytest.mark.parametrize("url", ["/api/portfolios", "/api/backtests"])
@pytest.mark.parametrize("as_yaml", [False, True])
def test_creation_rejects(client: TestClient, url: str, as_yaml: bool) -> None:
    for strategy, detail in BAD:
        r = client.post(url, json=body(strategy, as_yaml))
        assert (r.status_code, r.json()["detail"]) == (422, detail), strategy
    assert_nothing_written(client)


@pytest.mark.parametrize(
    "strategy",
    [
        {"kind": "target_weights", "weights": ["EUR1"]},
        valid("core_satellite") | {"satellites": 3},
        {"kind": "passive"},
        {"kind": "nonsense"},
    ],
)
def test_malformed_strategy_is_422_and_writes_nothing(
    client: TestClient, strategy: dict[str, Any]
) -> None:
    for as_yaml in (False, True):
        r = client.post("/api/portfolios", json=body(strategy, as_yaml))
        assert r.status_code == 422, r.text
        assert r.json()["detail"].startswith("sim.")
    assert_nothing_written(client)


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_is_accepted_with_foreign_benchmark_outside_portfolio(
    client: TestClient, kind: str
) -> None:
    spec = valid(kind) | {
        "cash_reserve": "0.1",
        "min_order": "5",
        "deploy_threshold": "0.02",
        "crisis": {"benchmark": "USD1", **CRISIS},
    }
    for as_yaml in (False, True):
        r = client.post("/api/portfolios", json=body(spec, as_yaml))
        assert r.status_code == 201, r.text


def test_every_documented_and_form_strategy_is_accepted(client: TestClient) -> None:
    blocks = re.findall(r"```yaml\n(.*?)```", DOCS.read_text(encoding="utf-8"), re.S)
    specs = [yaml.safe_load(b) for b in blocks]
    full = [s for s in specs if "kind" in s]
    full += [{"version": 1, "kind": "passive", "instrument": "WORLD_ETF", **s}
             for s in specs if "kind" not in s]  # fmt: skip  # the crisis block
    assert {s["kind"] for s in full} == {
        "passive",
        "core_satellite",
        "hybrid",
        "switch",
        "rebalance",
    }
    assert any("crisis" in s for s in full)
    for spec in full:
        request = body(spec, False)
        request["config"]["instruments"] = [
            "WORLD_ETF", "STOCK_A", "STOCK_B", "STOCK_C", "STOCK_D",
        ]  # fmt: skip
        r = client.post("/api/portfolios", json=request)
        assert r.status_code == 201, (spec, r.text)
        parse_strategy_yaml(yaml.safe_dump(spec))
    # Exactly what PortfoliosView.vue and OnboardingFlow.vue send (no "version").
    forms: list[dict[str, Any]] = [
        {"kind": "hold"},
        {"kind": "target_weights", "weights": {"EUR1": "1"}},
        {"kind": "passive", "instrument": "EUR1"},
        {"kind": "hybrid", "core": "EUR1", "universe": ["EUR3"], "holdings": 1},
        {"kind": "core_satellite", "core": "EUR1", "core_weight": "0.7", "satellites": ["EUR3"]},
    ]
    for spec in forms:
        r = client.post("/api/portfolios", json=body(spec, False))
        assert r.status_code == 201, (spec, r.text)


def test_strategy_versions_reject_and_accept(client: TestClient) -> None:
    pid = client.post("/api/portfolios", json=body(valid("passive"), False)).json()["portfolio_id"]
    url = f"/api/portfolios/{pid}/strategy-versions"
    for strategy, detail in BAD:
        if detail.startswith("sim.currency"):
            detail = outside("USD1")
        for payload in (
            {"strategy": strategy},
            {"strategy_yaml": yaml.safe_dump({"version": 1, **strategy})},
        ):
            r = client.post(url, json={"reason": "x", **payload})
            assert (r.status_code, r.json()["detail"]) == (422, detail), strategy
    assert [v["version"] for v in client.get(url).json()] == [1]
    changed = valid("passive") | {"crisis": {"benchmark": "USD1", **CRISIS}}
    assert client.post(url, json={"reason": "x", "strategy": changed}).status_code == 201


@pytest.mark.parametrize(("kind", "key"), [("passive", "instrument"), ("hybrid", "core")])
def test_empty_yaml_line_is_rejected(client: TestClient, kind: str, key: str) -> None:
    spec = {k: v for k, v in valid(kind).items() if k != key}
    request = body(spec, True)
    request["config"]["strategy_yaml"] += f"{key}:\n"
    for url in ("/api/portfolios", "/api/backtests"):
        r = client.post(url, json=request)
        detail = f"sim.invalid_config:{key} must name an instrument"
        assert (r.status_code, r.json()["detail"]) == (422, detail)
    assert_nothing_written(client)


def test_resubmitting_a_form_strategy_from_the_tab(client: TestClient) -> None:
    """The tab sends the stored strategy plus ``version: 1``: no change, guardrails still save."""
    spec = {"kind": "passive", "instrument": "EUR1"}
    pid = client.post("/api/portfolios", json=body(spec, False)).json()["portfolio_id"]
    url = f"/api/portfolios/{pid}/strategy-versions"
    sent = {"reason": "x", "strategy_yaml": yaml.safe_dump({"version": 1, **spec})}
    r = client.post(url, json=sent)
    assert (r.status_code, r.json()["detail"]) == (422, "sim.config_unchanged")
    r = client.post(url, json=sent | {"guardrails": {"max_position_weight": "0.5"}})
    assert r.status_code == 201, r.text


def test_stored_portfolio_opens_continues_and_replays(client: TestClient, tmp_path: Path) -> None:
    """As created before #200: directly through the simulator, past the input checks."""
    engine = client.app.state.engine  # type: ignore[attr-defined]
    store, ledger = MarketStore(tmp_path), LedgerService(engine)
    for iid in ("EUR1", "EUR3"):
        ledger.add_instrument(Instrument(iid, InstrumentType.STOCK, "EUR"))
        store.write_bars(
            [Bar(iid, date(2021, m, 4), D("10"), None, None, "t", f"t:{m}") for m in range(1, 7)],
            NOW,
        )
    spec = {
        "kind": "target_weights",
        "weights": {"EUR1": "0.5", "TYPO": "0.5"},
        "bogus": 1,
        "crisis": {"benchmark": "TYPO", **CRISIS},
    }
    config = SimConfig(tuple(HELD), date(2021, 1, 1), D("1000"), D("100"), 1, strategy=spec)
    sim = Simulator(ledger, store, engine)
    for pid in ("chunked", "once"):
        sim.create(pid, pid, config, NOW)
    sim.advance("chunked", date(2021, 3, 31))
    opened = client.get("/api/portfolios/chunked")
    assert opened.status_code == 200
    assert opened.json()["config"]["strategy"] == spec
    for path in ("holdings", "crisis", "decisions", "strategy-versions"):
        assert client.get(f"/api/portfolios/chunked/{path}").status_code == 200, path
    sim.advance("chunked")
    sim.advance("once")

    def journal(pid: str) -> list[object]:
        return [(type(e).__name__, e.event_time, str(getattr(e, "quantity", None)))
                for e in ledger.events(pid)]  # fmt: skip

    assert journal("chunked") == journal("once")
    assert any(type(e).__name__ == "Buy" for e in ledger.events("once"))
    replay = run_counterfactual(engine, store, "once", Alternative("replay"), date(2021, 3, 4))
    assert replay["actual"] == replay["counterfactual"]
    assert replay["diverging_decisions"] == []
    # A recorded version is replayed as it is, too.
    run_counterfactual(engine, store, "once", Alternative("version", version=1), date(2021, 3, 4))
    # A guardrail-only version of such a portfolio still works through the API.
    r = client.post(
        "/api/portfolios/once/strategy-versions",
        json={"reason": "x", "guardrails": {"max_position_weight": "0.9"}},
    )
    assert r.status_code == 201, r.text
    assert list_versions(engine, "once")[-1].strategy == spec


@pytest.mark.parametrize(
    ("strategy", "message"),
    [
        ({"kind": "passive", "instrument": "TYPO"}, outside("TYPO")),
        ({"kind": "hold", "bogus": 1}, "unknown strategy parameter 'bogus'"),
        (
            {"kind": "hold", "crisis": {"benchmark": "TYPO", **CRISIS}},
            "sim.instrument_unknown:TYPO",
        ),
    ],
)
def test_counterfactual_strategy_is_checked(
    tmp_path: Path, strategy: dict[str, Any], message: str
) -> None:
    w = world(tmp_path)
    w.store.write_bars([Bar("S", date(2021, 1, 4), D("10"), None, None, "t", "t:1")], NOW)
    config = SimConfig(("S",), date(2021, 1, 1), D("1000"), strategy={"kind": "hold"})
    w.sim.create("p", "p", config, NOW)
    w.sim.advance("p")
    before = snapshot(w, "p")
    alt = Alternative("strategy", strategy)
    with pytest.raises(CounterfactualError, match=f"invalid_strategy:.*{re.escape(message)}"):
        run_counterfactual(w.engine, w.store, "p", alt, date(2021, 1, 4))
    assert snapshot(w, "p") == before


def test_variants_reject_only_what_the_grid_introduces() -> None:
    crisis = {"benchmark": "OLD", **CRISIS}
    base = SimConfig(
        ("EUR1", "EUR3"), date(2021, 1, 1), D("1000"),
        strategy=valid("core_satellite") | {"crisis": crisis},
    )  # fmt: skip
    known = {"EUR1", "EUR2", "EUR3"}.__contains__  # "OLD" is stored but unknown: not re-judged
    assert expand_grid(base, {"core_weight": ["0.6"]}, 8, known)
    for grid, detail in (
        ({"satellites": [["TYPO"]]}, outside("TYPO")),
        ({"core": ["EUR2"]}, outside("EUR2")),
        ({"crisis.benchmark": ["TYPO"]}, "sim.instrument_unknown:TYPO"),
        ({"core": [["EUR1"]]}, "core must name an instrument"),
        ({"satellites": ["EUR3"]}, "satellites must be a list"),
    ):
        with pytest.raises(VariantError, match=detail):
            expand_grid(base, grid, 8, known)
    assert expand_grid(base, {"crisis.benchmark": ["EUR2"]}, 8, known)
