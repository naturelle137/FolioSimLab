"""Onboarding state and theme settings (persisted in the settings store)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import InstrumentType


def test_fresh_install_is_pending(tmp_path: Path) -> None:
    c = TestClient(create_app(tmp_path))
    assert c.get("/api/settings/onboarding").json() == {"status": "pending", "step": "welcome"}


def test_progress_skip_and_finish_persist_across_restart(tmp_path: Path) -> None:
    c = TestClient(create_app(tmp_path))
    for body in (
        {"status": "in_progress", "step": "data"},
        {"status": "skipped", "step": "data"},  # skip keeps the step: resumable
    ):
        assert c.put("/api/settings/onboarding", json=body).json() == body
        assert TestClient(create_app(tmp_path)).get("/api/settings/onboarding").json() == body
    done = {"status": "done", "step": "portfolio"}
    c.put("/api/settings/onboarding", json=done)
    assert TestClient(create_app(tmp_path)).get("/api/settings/onboarding").json() == done
    # restart from Settings
    restart = {"status": "in_progress", "step": "welcome"}
    assert c.put("/api/settings/onboarding", json=restart).json() == restart


@pytest.mark.parametrize(
    "body",
    [{"status": "bogus", "step": "welcome"}, {"status": "done", "step": "nope"}],
)
def test_invalid_onboarding_rejected(tmp_path: Path, body: dict[str, str]) -> None:
    c = TestClient(create_app(tmp_path))
    assert c.put("/api/settings/onboarding", json=body).status_code == 422


def test_existing_portfolio_counts_as_done_without_writing(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    InstrumentMaster(app.state.engine).upsert(Instrument("E", "World", "EUR", InstrumentType.ETF))
    c = TestClient(app)
    body = {
        "name": "Test",
        "config": {
            "instruments": ["E"],
            "start_date": "2020-01-01",
            "start_capital": "1000",
            "strategy": {"kind": "hold"},
        },
    }
    assert c.post("/api/portfolios", json=body).status_code == 201
    assert c.get("/api/settings/onboarding").json()["status"] == "done"
    with app.state.engine.connect() as conn:  # reading stored nothing
        rows = conn.execute(text("SELECT 1 FROM setting WHERE key = 'onboarding'")).fetchall()
    assert rows == []


def test_theme_defaults_to_light_and_persists(tmp_path: Path) -> None:
    c = TestClient(create_app(tmp_path))
    assert c.get("/api/settings/theme").json() == {"theme": "light"}
    assert c.put("/api/settings/theme", json={"theme": "hc-dark"}).json() == {"theme": "hc-dark"}
    assert TestClient(create_app(tmp_path)).get("/api/settings/theme").json() == {
        "theme": "hc-dark"
    }
    assert c.put("/api/settings/theme", json={"theme": "neon"}).status_code == 422
