import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foliosimlab import __version__
from foliosimlab.app.cli import main
from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import InstrumentType


def test_health(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / "d"))
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"version": __version__, "data_dir": str(tmp_path / "d")}


def test_migration_runs_on_startup(tmp_path: Path) -> None:
    create_app(tmp_path)
    with sqlite3.connect(tmp_path / "foliosimlab.sqlite") as c:
        assert c.execute("select version_num from alembic_version").fetchone() == ("0017",)


def test_static_served_and_api_wins(tmp_path: Path) -> None:
    static = tmp_path / "web"
    static.mkdir()
    (static / "index.html").write_text("<h1>hi</h1>")
    client = TestClient(create_app(tmp_path / "d", static))
    assert "hi" in client.get("/").text
    assert client.get("/api/health").status_code == 200


@pytest.mark.parametrize("mcp_http", [False, True])
def test_client_routes_fall_back_to_index(tmp_path: Path, mcp_http: bool) -> None:
    static = tmp_path / "web"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<h1>hi</h1>")
    (static / "assets" / "app.js").write_text("js")
    client = TestClient(create_app(tmp_path / "d", static, mcp_http=mcp_http))
    for url in ("/depots", "/depots/abc-123", "/depots/abc-123/", "/einstellungen?x=1", "/apix"):
        r = client.get(url)
        assert (r.status_code, r.text) == (200, "<h1>hi</h1>"), url
        assert r.headers["content-type"].startswith("text/html")
        assert client.head(url).status_code == 200, url
    assert client.get("/assets/app.js").text == "js"
    unknown = [
        "/api",
        "/api/",
        "/api/nope",
        "/api/portfolios/x/nope",
        "http://testserver//api/nope",
    ]
    if not mcp_http:
        unknown += ["/mcp", "/mcp/x"]
    for url in unknown:
        r = client.get(url)
        assert (r.status_code, r.json()) == (404, {"detail": "Not Found"}), url
    assert client.post("/depots/abc-123").status_code == 405


def test_cli_version_and_mcp(capsys: object) -> None:
    assert main(["version"]) == 0


def test_list_simulation_portfolios(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    InstrumentMaster(app.state.engine).upsert(Instrument("E", "World", "EUR", InstrumentType.ETF))
    client = TestClient(app)
    assert client.get("/api/portfolios").json() == []
    body = {
        "name": "Test",
        "config": {
            "instruments": ["E"],
            "start_date": "2020-01-01",
            "start_capital": "1000",
            "strategy_yaml": "version: 1\nkind: passive\ninstrument: E\n",
        },
    }
    created = client.post("/api/portfolios", json=body).json()
    response = client.get("/api/portfolios")
    assert response.status_code == 200
    assert [(p["portfolio_id"], p["name"]) for p in response.json()] == [
        (created["portfolio_id"], "Test")
    ]
