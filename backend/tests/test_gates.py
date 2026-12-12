"""Promotion gates use synthetic fold results only."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from foliosimlab.app import cli
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.research.benchmarks import BenchmarkRegistry
from foliosimlab.research.gates import (
    DEFINITIONS_FILE,
    GateError,
    evaluate,
    load_gates,
    register_gates,
    verify_gates,
)
from foliosimlab.research.models import ModelRegistry


def metrics() -> dict[str, Any]:
    return {"rank_ic": ["0.12"] * 5, "turnover": "0.5", "max_drawdown": "-0.2"}


def test_each_gate_passes_and_fails() -> None:
    gates = load_gates()
    base = {"rank_ic": ["0.1"] * 5, "max_drawdown": "-0.2"}
    assert all(evaluate(metrics(), base, gates).values())
    for key, value, gate in [
        ("rank_ic", ["0"] * 5, "rank_ic"),
        ("turnover", "1.1", "turnover"),
        ("max_drawdown", "-0.26", "drawdown"),
    ]:
        candidate = metrics()
        candidate[key] = value
        assert not evaluate(candidate, base, gates)[gate]
    candidate = metrics()
    candidate["rank_ic"] = ["0.12"] * 4
    base["rank_ic"] = ["0.1"] * 4
    assert not evaluate(candidate, base, gates)["min_folds"]
    candidate["turnover"] = "NaN"
    with pytest.raises(GateError):
        evaluate(candidate, base, gates)


def test_fixed_before_results_and_immutable(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    path = tmp_path / "gates.yaml"
    path.write_text(DEFINITIONS_FILE.read_text())
    before = "2000-01-01T00:00:00+00:00"
    register_gates(engine, path)
    with pytest.raises(GateError, match="before"):
        verify_gates(engine, before, path)
    with engine.begin() as conn, pytest.raises(DBAPIError):
        conn.execute(text("DELETE FROM gate_registration"))
    path.write_text(path.read_text().replace('"1"', '"2"'))
    with pytest.raises(GateError, match="changed"):
        verify_gates(engine, "2999-01-01T00:00:00+00:00", path)


def test_cli_first_promotion_and_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    engine = make_engine(tmp_path)
    run_migrations(engine)
    BenchmarkRegistry(engine).register()
    assert cli.main(["research", "gates", "register"]) == 0
    reg = ModelRegistry(engine, tmp_path)

    def add(m: dict[str, Any]) -> None:
        reg.register(
            "ridge",
            "ridge",
            b"weights",
            hyperparameters={},
            training_start=date(2010, 1, 1),
            training_end=date(2011, 1, 1),
            feature_set_id="f",
            benchmark_id="msci-world",
            metrics=m,
        )

    add(metrics())
    path = tmp_path / "benchmark.json"
    path.write_text(
        json.dumps(
            {
                "benchmark_id": "msci-world",
                "version": 1,
                "metrics": {"rank_ic": ["0.1"] * 5, "max_drawdown": "-0.2"},
            }
        )
    )
    assert (
        cli.main(["research", "models", "promote", "ridge", "1", "--benchmark-metrics", str(path)])
        == 0
    )
    assert "rank_ic: PASS" in capsys.readouterr().out
    history = reg.history("ridge", 1)[-1]
    assert history["gate_version"] == 2 and history["gate_hash"]
    assert all(history["gate_results"].values())
    bad = metrics()
    bad["turnover"] = "2"
    add(bad)
    assert cli.main(["research", "models", "promote", "ridge", "2"]) == 1
    assert reg.get("ridge", 1).status == "champion"
    assert len(reg.history("ridge", 2)) == 1
