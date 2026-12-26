"""Exercise the MCP protocol against an isolated synthetic data directory."""

import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import InstrumentType


def test_stdio(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    InstrumentMaster(app.state.engine).upsert(
        Instrument("TEST", "Synthetic", "EUR", InstrumentType.EQUITY, isin="DE000SYNTH01")
    )
    InstrumentMaster(app.state.engine).upsert(
        Instrument("USD", "Synthetic USD", "USD", InstrumentType.EQUITY)
    )

    async def exercise() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "foliosimlab.app.cli", "mcp"],
            env={**os.environ, "FOLIOSIMLAB_DATA_DIR": str(tmp_path)},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
            assert {
                "list_portfolios",
                "get_positions",
                "get_transactions",
                "get_performance",
                "get_withdrawal_report",
                "compare_portfolios",
                "get_decisions",
                "explain_decision",
                "get_data_status",
                "list_strategies",
                "list_instruments",
                "create_portfolio",
                "advance_portfolio",
                "run_backtest",
                "run_counterfactual",
                "project_portfolio",
                "update_portfolio",
                "delete_portfolio",
                "record_real_transaction",
                "record_vorabpauschale_debit",
                "tax_year_report",
                "reverse_real_transaction",
            } <= names
            assert {"get_watch_rules", "set_watch_rules", "concentration_proposals"} <= names
            await session.call_tool(
                "set_watch_rules",
                {"concentration_enabled": False, "concentration_threshold": "0.25"},
            )
            rules = (await session.call_tool("get_watch_rules", {})).structuredContent or {}
            assert rules["data"]["concentration"] == {"enabled": False, "threshold": "0.25"}
            instruments = await session.call_tool("list_instruments", {})
            assert (instruments.structuredContent or {})["disclaimer"] is True
            listed_instruments = (instruments.structuredContent or {})["data"]
            assert [(i["id"], i["currency"], i["simulatable"]) for i in listed_instruments] == [
                ("TEST", "EUR", True),
                ("USD", "USD", False),
            ]
            for tool in ("create_portfolio", "run_backtest"):
                rejected = await session.call_tool(
                    tool,
                    {
                        "name": "Foreign",
                        "config": {
                            "instruments": ["TEST", "USD"],
                            "start_date": "2020-01-01",
                            "start_capital": "100.00",
                        },
                    },
                )
                assert rejected.isError
                assert "sim.currency_not_modelled:USD" in str(rejected.structuredContent)
                for strategy, detail in (
                    ({"kind": "passive", "instrument": "TYPO"}, "instrument_not_in_portfolio:TYPO"),
                    ({"kind": "hold", "bogus": 1}, "unknown strategy parameter 'bogus'"),
                    (
                        {
                            "kind": "hold",
                            "crisis": {
                                "benchmark": "TYPO",
                                "benchmark_drawdown": {"act": "0.3"},
                            },
                        },
                        "instrument_unknown:TYPO",
                    ),
                ):
                    rejected = await session.call_tool(
                        tool,
                        {
                            "name": "Silent",
                            "config": {
                                "instruments": ["TEST"],
                                "start_date": "2020-01-01",
                                "start_capital": "100.00",
                                "strategy": strategy,
                            },
                        },
                    )
                    assert rejected.isError
                    assert detail in str(rejected.structuredContent)
            created = await session.call_tool(
                "create_portfolio",
                {
                    "name": "Synthetic",
                    "config": {
                        "instruments": ["TEST"],
                        "start_date": "2020-01-01",
                        "start_capital": "100.00",
                    },
                },
            )
            assert not created.isError
            pid = (created.structuredContent or {})["data"]["portfolio_id"]
            listed = await session.call_tool("list_portfolios", {})
            assert (listed.structuredContent or {})["data"][0]["portfolio_id"] == pid
            assert (
                (await session.call_tool("get_positions", {"portfolio_id": pid})).structuredContent
                or {}
            )["data"] == []
            assert (
                (
                    await session.call_tool("get_transactions", {"portfolio_id": pid})
                ).structuredContent
                or {}
            )["data"] == []
            assert (
                (
                    await session.call_tool("get_performance", {"portfolio_id": pid})
                ).structuredContent
                or {}
            )["disclaimer"]
            assert (
                (
                    await session.call_tool("advance_portfolio", {"portfolio_id": pid})
                ).structuredContent
                or {}
            )["data"]["job_id"]
            taken_over = await session.call_tool(
                "create_portfolio",
                {
                    "name": "German Excel",
                    "config": {
                        "instruments": [],
                        "start_date": "2020-01-01",
                        "start_capital": "0",
                        "opening_csv": "isin;quantity;avg_cost;acquired\r\n"
                        "DE000SYNTH01;12,5;78,40;15.03.2019\r\n",
                    },
                },
            )
            assert not taken_over.isError, taken_over.structuredContent
            fetched = await session.call_tool(
                "get_portfolio",
                {"portfolio_id": (taken_over.structuredContent or {})["data"]["portfolio_id"]},
            )
            config = (fetched.structuredContent or {})["data"]["config"]
            (position,) = config["opening_positions"]
            assert (position["quantity"], position["avg_cost"], position["acquired"]) == (
                "12.5",
                "78.40",
                "2019-03-15",
            )
            missing = await session.call_tool("get_portfolio", {"portfolio_id": "missing"})
            assert missing.isError and (missing.structuredContent or {})["disclaimer"]
            assert (await session.list_resources()).resources
            assert (
                await session.get_prompt("explain_last_decision", {"portfolio_id": pid})
            ).messages

    asyncio.run(exercise())


def test_http_opt_in_and_origin_protection(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    with TestClient(create_app(tmp_path / "off")) as client:
        assert client.post("/mcp/").status_code == 404
    with TestClient(
        create_app(tmp_path / "on", mcp_http=True), base_url="http://127.0.0.1:8000"
    ) as client:
        response = client.post(
            "/mcp/",
            headers={
                "Origin": "http://evil.example",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
        )
        assert response.status_code == 403
        response = client.post(
            "/mcp/",
            headers={"Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
        )
        assert response.status_code == 200
        assert "FolioSimLab" in response.text
