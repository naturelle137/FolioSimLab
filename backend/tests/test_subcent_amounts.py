"""EUR amounts with fractions of a cent are refused at creation (#317). Synthetic prices."""

import asyncio
import json
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from sqlalchemy import text

from foliosimlab.mcp.server import make_mcp
from test_opening import App

START = date(2023, 1, 2)
END = date(2023, 3, 31)

WITHDRAWAL = {"start": "2023-02"}
CASES: dict[str, tuple[str, Any]] = {
    "start_capital": ("start_capital", lambda a: {"start_capital": a}),
    "savings_amount": ("savings_amount", lambda a: {"savings_amount": a}),
    "fixed": (
        "withdrawal amount",
        lambda a: {"withdrawal": {**WITHDRAWAL, "amount": a}},
    ),
    "indexed": (
        "withdrawal amount",
        lambda a: {"withdrawal": {**WITHDRAWAL, "amount": a, "mode": "indexed", "indexation": "2"}},
    ),
    "savings_plan": (
        "savings plan amount",
        lambda a: {"savings_plans": [{"instrument_id": "E", "amount": a, "start": "2023-01"}]},
    ),
}
BAD = [
    ("33.333", "must have at most 2 decimal places"),
    ("99.999", "must have at most 2 decimal places"),
    ("1e308", "must be below 1000000000000"),
    ("1000000000000", "must be below 1000000000000"),
]


def setup(path: Path) -> App:
    app = App(path)
    app.instrument("E", "DE000SYNTH01")
    days = (START + timedelta(i) for i in range((END - START).days + 1))
    app.bars("E", {d: "50" for d in days if d.weekday() < 5})
    return app


def config(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "instruments": ["E"],
        "start_date": START.isoformat(),
        "start_capital": "1000",
        "strategy": {"kind": "passive", "instrument": "E"},
    }
    return base | changes


def stored_rows(app: App) -> int:
    with app.app.state.engine.connect() as c:
        return sum(
            c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
            for table in ("portfolio", "sim_portfolio", "savings_plan_version")
        )


def call(app: App, tool: str, arguments: dict[str, Any]) -> Any:
    async def run() -> Any:
        async with create_connected_server_and_client_session(make_mcp(app.app)) as session:
            return await session.call_tool(tool, arguments)

    return asyncio.run(run())


@pytest.mark.parametrize("case", CASES)
def test_http_and_mcp_refuse_the_amount_and_store_nothing(tmp_path: Path, case: str) -> None:
    app = setup(tmp_path)
    field, make = CASES[case]
    for amount, reason in BAD:
        cfg = config(**make(amount))
        for path in ("/api/portfolios", "/api/backtests"):
            r = app.client.post(path, json={"name": "x", "config": cfg})
            assert r.status_code == 422, (path, amount, r.text)
            assert r.json()["detail"] == f"sim.invalid_config:{field} {reason}"
        for tool in ("create_portfolio", "run_backtest"):
            result = call(app, tool, {"name": "x", "config": cfg})
            assert result.isError
            assert f"sim.invalid_config:{field} {reason}" in str(result.structuredContent)
    assert stored_rows(app) == 0


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize(
    "value", ['"NaN"', '"Infinity"', '"-Infinity"', "NaN", "Infinity", "1e400"]
)
def test_non_finite_amounts_are_a_422(tmp_path: Path, case: str, value: str) -> None:
    """Also the bare JSON literals, which the Python parser accepts."""
    app = setup(tmp_path)
    body = json.dumps({"name": "x", "config": config(**CASES[case][1]("@"))}).replace('"@"', value)
    for path in ("/api/portfolios", "/api/backtests"):
        r = app.client.post(path, content=body, headers={"content-type": "application/json"})
        assert r.status_code == 422, (path, r.text)
    assert stored_rows(app) == 0


@pytest.mark.parametrize(("amount", "reason"), BAD)
def test_plan_change_refuses_the_amount(tmp_path: Path, amount: str, reason: str) -> None:
    app = setup(tmp_path)
    pid = app.create(**config())
    before = stored_rows(app)
    r = app.client.post(
        f"/api/portfolios/{pid}/savings-plans",
        json={
            "reason": "change",
            "plans": [{"instrument_id": "E", "amount": amount, "start": "2023-01"}],
        },
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == f"sim.invalid_config:savings plan amount {reason}"
    assert stored_rows(app) == before


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("amount", ["33.33", "33.330"])
def test_two_decimals_run_to_the_last_day(tmp_path: Path, case: str, amount: str) -> None:
    app = setup(tmp_path)
    make = CASES[case][1]
    job = app.advance(app.create(**config(**make(amount))), END)
    assert (job["state"], job["last_day"], job["error"]) == ("done", END.isoformat(), None)
    result = call(
        app, "run_backtest", {"name": "m", "config": config(**make(amount)), "end": str(END)}
    )
    assert not result.isError, result.content
    job_id = result.structuredContent["data"]["job_id"]
    jobs = app.app.state.jobs.by_id
    while jobs[job_id].state == "running":
        time.sleep(0.01)
    assert (jobs[job_id].state, jobs[job_id].last_day) == ("done", END)


def store_old_config(app: App, case: str) -> str:
    """A portfolio as v1.2.5 stored it: created, then the sub-cent amount written directly."""
    pid = app.create(**config(**CASES[case][1]("33.33")))
    with app.app.state.engine.begin() as c:
        raw = c.execute(
            text("SELECT config FROM sim_portfolio WHERE portfolio_id=:p"), {"p": pid}
        ).scalar_one()
        assert raw.count('"33.33"') == 1
        c.execute(
            text("UPDATE sim_portfolio SET config=:c WHERE portfolio_id=:p"),
            {"c": raw.replace('"33.33"', '"33.333"'), "p": pid},
        )
    return pid


@pytest.mark.parametrize("case", ["start_capital", "savings_amount", "fixed", "indexed"])
@pytest.mark.parametrize("lang", ["de", "en"])
def test_stored_old_config_stays_readable_and_explains_the_stop(
    tmp_path: Path, case: str, lang: str
) -> None:
    app = setup(tmp_path)
    pid = store_old_config(app, case)
    job = app.advance(pid, END)
    assert job["state"] == "failed"
    assert job["error"].startswith("sim.amount_not_cent_exact:amount not cent-exact: ")
    assert app.client.put("/api/settings/language", json={"language": lang}).status_code < 300
    scheduler = app.app.state.scheduler
    scheduler._update_data = lambda detail: None  # no provider calls in tests
    assert scheduler.run("manual") is not None
    [run] = app.client.get("/api/scheduler/runs").json()
    [item] = run["detail"]["portfolios"]
    assert item["message_key"] == "sim.amount_not_cent_exact"
    assert item["message"].startswith("Die Simulation" if lang == "de" else "The simulation")
    assert ("neues Depot" if lang == "de" else "new portfolio") in item["message"]

    paths = [
        path
        for path, operations in app.app.openapi()["paths"].items()
        if "get" in operations and path.startswith("/api/portfolios")
    ]
    assert len(paths) > 8
    for path in [*paths, "/api/compare"]:
        report = app.client.get(f"/api/portfolios/{pid}").json()["tax_year"]
        year = str(report["year"]) if report else "2020"
        url = path.replace("{pid}", pid).replace("{seq}", "1").replace("{year}", year)
        params: dict[str, Any] = {}
        if url.endswith("/diff"):
            params = {"to": 1, "base": 1}
        if url == "/api/compare":
            params = {"ids": pid, "details": True}
        r = app.client.get(url, params=params)
        # A portfolio stopped on its first day has no decision to explain.
        expected = 404 if "{seq}" in path and not app.client.get(
            f"/api/portfolios/{pid}/decisions"
        ).json() else 200  # fmt: skip
        if "/tax-year/" in path and not report:  # no closed year of a real depot
            expected = 404
        assert r.status_code == expected, (url, r.text)
    cfg = app.client.get(f"/api/portfolios/{pid}").json()["config"]
    assert "33.333" in json.dumps(cfg)  # nothing was rounded on the way
