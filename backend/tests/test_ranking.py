"""Synthetic ranking, out-of-sample labels, and immutable registration."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from foliosimlab.app.cli import main
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.data.ports import Bar
from foliosimlab.data.store import MarketStore
from foliosimlab.research.features import FEATURE_SCHEMA
from foliosimlab.research.models import ModelRegistry
from foliosimlab.research.ranking import _metrics, train


def test_training_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sid = "a" * 64
    start = date(2020, 1, 1)
    rows, bars = [], []
    for i in range(8):
        iid = str(i)
        for n in range(14):
            day = start + timedelta(days=n)
            bars.append(Bar(iid, day, Decimal(100 + n * (i + 1)), Decimal(1), None, "syn", "test"))
            if n < 12:
                rows.append(
                    dict(
                        decision_date=day,
                        instrument_id=iid,
                        feature="signal",
                        version=1,
                        value=None if i == 0 and n == 5 else Decimal(i),
                        status="missing" if i == 0 and n == 5 else "ok",
                        reason="synthetic gap" if i == 0 and n == 5 else None,
                    )
                )
    noise = [0, 7, 2, 5, 6, 1, 4, 3]
    rows += [
        dict(
            row,
            feature="noise",
            value=Decimal(noise[int(str(row["instrument_id"]))]),
            status="ok",
            reason=None,
        )
        for row in rows
    ]
    (tmp_path / "features").mkdir()
    pq.write_table(
        pa.Table.from_pylist(rows, schema=FEATURE_SCHEMA), tmp_path / "features" / f"{sid}.parquet"
    )
    MarketStore(tmp_path).write_bars(bars, datetime(2020, 1, 1, tzinfo=UTC))
    engine = make_engine(tmp_path)
    run_migrations(engine)
    reg = ModelRegistry(engine, tmp_path)
    cfg = dict(
        snapshot_id=sid,
        features=["signal"],
        kind="linear",
        horizon=1,
        model_id="model",
        benchmark_id="benchmark",
        splits=dict(mode="expanding", train_size=5, test_size=3),
    )
    report = train(tmp_path, cfg, reg)
    assert all(f["metrics"]["ic"] > 0.99 for f in report["folds"])
    assert report["folds"][0]["excluded_test"] == 1
    repeat = train(tmp_path, cfg, reg)
    assert [f["scores"] for f in report["folds"]] == [f["scores"] for f in repeat["folds"]]
    assert reg.list_models()[0].feature_set_id == sid
    assert reg.list_models()[0].training_end == start + timedelta(days=3)
    assert json.loads(reg.load_artifact(reg.list_models()[0]))["features"] == ["signal"]
    cfg["kind"] = "naive"
    cfg["features"] = ["noise"]
    noise_report = train(tmp_path, cfg, reg)
    assert all(abs(f["metrics"]["ic"]) < 0.2 for f in noise_report["folds"])
    cfg["features"] = ["signal"]
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    assert main(["research", "models", "train", "--config", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["folds"][0]["metrics"]["ic"] > 0.99


def test_noise_ic() -> None:
    result = _metrics(list(range(8)), [0, 7, 2, 5, 6, 1, 4, 3], 0.25)
    assert result is not None and abs(result["ic"]) < 0.2
