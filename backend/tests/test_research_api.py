"""``/api/research``: read-only models, benchmarks and walk-forward reports."""

import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.research.benchmarks import BenchmarkRegistry
from foliosimlab.research.gates import gate_hash, load_gates, register_gates
from foliosimlab.research.models import ModelRegistry

REPORT = {
    "config_hash": "abc123",
    "benchmark": {"id": "msci-world", "version": 1},
    "feature_snapshot": {"snapshot_id": "snap-1", "features": []},
    "folds": [{}, {}, {}],
    "aggregate": {"twr": {"n": 3, "mean": "0.0500", "std": "0.0100"}},
    "disclaimer": "Descriptive statistics of a simulation; not investment advice.",
}


def test_empty(tmp_path: Path) -> None:
    c = TestClient(create_app(tmp_path))
    assert c.get("/api/research/models").json() == []
    assert c.get("/api/research/benchmarks").json() == []
    assert c.get("/api/research/reports").json() == {"reports": [], "unreadable": []}
    assert c.get("/api/research/models/nope/1").status_code == 404
    assert c.get("/api/research/models/nope/1").json()["detail"] == "research.model_not_found"


GATES = {"min_folds": True, "rank_ic": True, "turnover": True, "drawdown": True}


def test_models_with_promotion_history(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    reg = ModelRegistry(app.state.engine, tmp_path)
    register_gates(app.state.engine)
    m = reg.register(
        "ridge", "ridge", b"w", hyperparameters={"alpha": "0.5"}, training_start=date(2015, 1, 1),
        training_end=date(2019, 12, 31), feature_set_id="fs-1", benchmark_id="bm-1",
        metrics={"ic": D("0.0312")}, code_ver="v0-test",
    )  # fmt: skip
    reg.promote(m, GATES, "gates passed", gate_version=2, gate_hash=gate_hash(load_gates()))
    c = TestClient(app)
    [row] = c.get("/api/research/models").json()
    assert (row["model_id"], row["version"], row["status"]) == ("ridge", 1, "champion")
    assert row["metrics"] == {"ic": "0.0312"}
    assert row["training_start"] == "2015-01-01"
    d = c.get("/api/research/models/ridge/1").json()
    assert d["hyperparameters"] == {"alpha": "0.5"}
    assert [e["status"] for e in d["history"]] == ["candidate", "champion"]
    assert d["history"][1]["gate_results"] == GATES
    assert d["history"][1]["reason"] == "gates passed"
    assert c.get("/api/research/models/ridge/2").status_code == 404


def test_benchmarks(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    BenchmarkRegistry(app.state.engine).register()
    rows = TestClient(app).get("/api/research/benchmarks").json()
    assert rows
    first = rows[0]
    assert len(first["content_hash"]) == 64
    assert {"id", "version", "kind", "instruments", "rebalancing", "currency"} <= set(first)


def test_reports_listed_and_broken_files_flagged(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    folder = tmp_path / "research" / "reports"
    folder.mkdir(parents=True)
    (folder / "a.json").write_text(json.dumps(REPORT))
    (folder / "broken.json").write_text("{not json")
    (folder / "partial.json").write_text(json.dumps({"config_hash": "x"}))
    out = TestClient(app).get("/api/research/reports").json()
    [r] = out["reports"]
    assert (r["file"], r["config_hash"], r["benchmark"]) == ("a.json", "abc123", "msci-world@1")
    assert (r["feature_snapshot_id"], r["fold_count"]) == ("snap-1", 3)
    assert r["aggregate"]["twr"]["mean"] == "0.0500"
    assert out["unreadable"] == ["broken.json", "partial.json"]


def test_forecasts_expose_pit_flag_and_folds(tmp_path: Path) -> None:
    folder = tmp_path / "research" / "forecasts"
    folder.mkdir(parents=True)
    base = {"config_hash": "h", "kind": "linear", "quantiles": [0.1, 0.9], "disclaimer": "d",
            "horizons": [{"horizon": 1, "folds": [{"fold": 0}], "overall": {"n": 1}}]}  # fmt: skip
    (folder / "a.json").write_text(json.dumps({**base, "model_id": "syn"}), encoding="utf-8")
    bench = {**base, "model_id": "chronos-2", "pit_clean": False, "label": "not PIT-clean"}
    (folder / "b.json").write_text(json.dumps(bench), encoding="utf-8")
    (folder / "c.json").write_text("{", encoding="utf-8")
    body = TestClient(create_app(tmp_path)).get("/api/research/forecasts").json()
    by_id = {r["model_id"]: r for r in body["reports"]}
    assert by_id["syn"]["pit_clean"] is True and by_id["syn"]["label"] is None
    chronos = by_id["chronos-2"]
    assert chronos["pit_clean"] is False and chronos["label"] == "not PIT-clean"
    assert by_id["syn"]["horizons"][0]["folds"] == [{"fold": 0}]
    assert body["unreadable"] == ["c.json"]
