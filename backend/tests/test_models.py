"""Model registry: round trip, artifact integrity, immutability, gated promotion."""

import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from foliosimlab.app import cli
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.research.gates import gate_hash, load_gates, register_gates
from foliosimlab.research.models import (
    ArtifactError,
    ModelRecord,
    ModelRegistry,
    ModelStatus,
    PromotionRefused,
    RegistryError,
)


@pytest.fixture
def reg(tmp_path: Path) -> ModelRegistry:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    return ModelRegistry(engine, tmp_path)


def add(reg: ModelRegistry, blob: bytes = b"weights", mid: str = "ridge") -> ModelRecord:
    return reg.register(
        mid, "ridge", blob, hyperparameters={"alpha": "0.5"}, training_start=date(2015, 1, 1),
        training_end=date(2019, 12, 31), feature_set_id="fs-1", benchmark_id="bm-1",
        metrics={"ic": D("0.0312")}, code_ver="v0-test",
    )  # fmt: skip


def test_round_trip(reg: ModelRegistry, tmp_path: Path) -> None:
    m = add(reg)
    assert (m.version, m.status, m.metrics) == (1, ModelStatus.CANDIDATE, {"ic": "0.0312"})
    assert m == reg.get("ridge", 1) == reg.list_models()[0]
    assert (m.kind, m.hyperparameters, m.code_version) == ("ridge", {"alpha": "0.5"}, "v0-test")
    assert (m.training_start, m.feature_set_id, m.benchmark_id) == (
        date(2015, 1, 1),
        "fs-1",
        "bm-1",
    )
    assert m.artifact_path == "models/ridge/v1.bin"
    assert (tmp_path / m.artifact_path).read_bytes() == b"weights"
    assert reg.load_artifact(m) == b"weights"


def test_float_metric_rejected(reg: ModelRegistry) -> None:
    with pytest.raises(RegistryError):
        reg.register("x", "k", b"a", hyperparameters={}, training_start=date(2020, 1, 1),
                     training_end=date(2020, 2, 1), feature_set_id="f", benchmark_id="b",
                     metrics={"ic": 0.1})  # fmt: skip


def test_tampered_artifact_detected(reg: ModelRegistry, tmp_path: Path) -> None:
    m = add(reg)
    (tmp_path / m.artifact_path).write_bytes(b"evil")
    with pytest.raises(ArtifactError, match="modified"):
        reg.load_artifact(m)
    (tmp_path / m.artifact_path).unlink()
    with pytest.raises(ArtifactError, match="unreadable"):
        reg.load_artifact(m)


def test_versions_are_immutable_and_never_overwrite(reg: ModelRegistry, tmp_path: Path) -> None:
    a, b = add(reg, b"one"), add(reg, b"two")
    assert (a.version, b.version) == (1, 2)
    assert (tmp_path / a.artifact_path).read_bytes() == b"one"
    assert reg.load_artifact(a) == b"one"
    with reg._engine.begin() as c, pytest.raises(DBAPIError, match="immutable"):
        c.execute(text("UPDATE model_version SET kind='x'"))
    with reg._engine.begin() as c, pytest.raises(DBAPIError, match="immutable"):
        c.execute(text("DELETE FROM model_version"))
    with reg._engine.begin() as c, pytest.raises(DBAPIError, match="immutable"):
        c.execute(text("DELETE FROM model_status_event"))


def test_existing_artifact_file_is_not_overwritten(reg: ModelRegistry, tmp_path: Path) -> None:
    (tmp_path / "models" / "ridge").mkdir(parents=True)
    (tmp_path / "models" / "ridge" / "v1.bin").write_bytes(b"stray")
    with pytest.raises(FileExistsError):
        add(reg)
    assert (tmp_path / "models/ridge/v1.bin").read_bytes() == b"stray"
    assert reg.list_models() == []  # transaction rolled back


def test_promotion_refused_without_passing_gates(reg: ModelRegistry) -> None:
    register_gates(reg._engine)
    m = add(reg)
    for gates in ({}, {"min_folds": True, "rank_ic": False, "turnover": True, "drawdown": True}):
        with pytest.raises(PromotionRefused):
            reg.promote(m, gates, gate_version=2, gate_hash=gate_hash(load_gates()))
    assert reg.get("ridge", 1).status is ModelStatus.CANDIDATE
    assert len(reg.history("ridge", 1)) == 1


def test_promote_retires_previous_champion(reg: ModelRegistry) -> None:
    register_gates(reg._engine)
    a, b = add(reg), add(reg)
    gates = {"min_folds": True, "rank_ic": True, "turnover": True, "drawdown": True}
    assert (
        reg.promote(a, gates, gate_version=2, gate_hash=gate_hash(load_gates())).status
        is ModelStatus.CHAMPION
    )
    assert (
        reg.promote(b, gates, gate_version=2, gate_hash=gate_hash(load_gates())).status
        is ModelStatus.CHAMPION
    )
    assert reg.get("ridge", 1).status is ModelStatus.RETIRED
    assert reg.history("ridge", 2)[-1]["gate_results"] == gates
    with pytest.raises(RegistryError):
        reg.promote(
            a, gates, gate_version=2, gate_hash=gate_hash(load_gates())
        )  # retired models cannot come back
    assert reg.retire(b, "stale").status is ModelStatus.RETIRED


def test_cli_list_show(reg: ModelRegistry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                       capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    add(reg)
    assert cli.main(["research", "models", "list"]) == 0
    assert "ridge\tv1\tridge\tcandidate" in capsys.readouterr().out
    assert cli.main(["research", "models", "show", "ridge"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["artifact_sha256"] and shown["history"][0]["status"] == "candidate"
    assert cli.main(["research", "models", "show", "nope"]) == 1


def test_migration_creates_tables(reg: ModelRegistry) -> None:
    eng: Engine = reg._engine
    with eng.connect() as c:
        assert c.execute(text("select version_num from alembic_version")).scalar_one() == "0015"
