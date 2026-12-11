import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from foliosimlab import __version__
from foliosimlab.app.cli import main
from foliosimlab.app.server import create_app


def test_health(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / "d"))
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"version": __version__, "data_dir": str(tmp_path / "d")}


def test_migration_runs_on_startup(tmp_path: Path) -> None:
    create_app(tmp_path)
    with sqlite3.connect(tmp_path / "foliosimlab.sqlite") as c:
        assert c.execute("select version_num from alembic_version").fetchone() == ("0007",)


def test_static_served_and_api_wins(tmp_path: Path) -> None:
    static = tmp_path / "web"
    static.mkdir()
    (static / "index.html").write_text("<h1>hi</h1>")
    client = TestClient(create_app(tmp_path / "d", static))
    assert "hi" in client.get("/").text
    assert client.get("/api/health").status_code == 200


def test_cli_version_and_mcp(capsys: object) -> None:
    assert main(["version"]) == 0
    assert main(["mcp"]) == 2


def test_list_simulation_portfolios(tmp_path: Path) -> None:
    from sqlalchemy import text

    app = create_app(tmp_path)
    with app.state.engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO portfolio VALUES ('p', 'Test', 'EUR', '2020-01-01', "
                "'2020-01-01', 'hold@1', 0)"
            )
        )
        c.execute(text("INSERT INTO sim_portfolio VALUES ('p', '{}', NULL)"))
    response = TestClient(app).get("/api/portfolios")
    assert response.status_code == 200
    assert response.json() == [{"portfolio_id": "p", "name": "Test"}]
