"""LightGBM ranking kind on a synthetic snapshot with a planted non-linear signal."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.data.ports import Bar
from foliosimlab.data.store import MarketStore
from foliosimlab.research.features import FEATURE_SCHEMA
from foliosimlab.research.models import ModelRegistry
from foliosimlab.research.ranking import train

pytest.importorskip("lightgbm")
SID = "b" * 64


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, ModelRegistry, dict[str, Any]]:
    rng = np.random.default_rng(7)
    start, days, n_inst = date(2020, 1, 1), 70, 24
    x = rng.uniform(-1, 1, size=(days, n_inst))
    rows, bars = [], []
    price = np.full(n_inst, 100.0)
    for d in range(days):
        day = start + timedelta(days=d)
        for i in range(n_inst):
            bars.append(
                Bar(str(i), day, Decimal(str(round(price[i], 6))), Decimal(1), None, "s", "t")
            )
            if d < days - 1:
                rows.append(
                    dict(decision_date=day, instrument_id=str(i), feature="u", version=1,
                         value=Decimal(str(round(x[d, i], 6))), status="ok", reason=None)
                )  # fmt: skip
        # Planted signal: next-day return is U-shaped in the feature (linear IC ~ 0).
        price = price * (1 + 0.05 * x[d] ** 2 + rng.normal(0, 0.002, n_inst))
    (tmp_path / "features").mkdir()
    pq.write_table(
        pa.Table.from_pylist(rows, schema=FEATURE_SCHEMA), tmp_path / "features" / f"{SID}.parquet"
    )
    MarketStore(tmp_path).write_bars(bars, datetime(2020, 1, 1, tzinfo=UTC))
    engine = make_engine(tmp_path)
    run_migrations(engine)
    cfg = dict(
        snapshot_id=SID, features=["u"], kind="linear", horizon=1, model_id="m",
        benchmark_id="b", splits=dict(mode="expanding", train_size=40, test_size=10),
    )  # fmt: skip
    return tmp_path, ModelRegistry(engine, tmp_path), cfg


def _ic(report: dict[str, Any]) -> float:
    return float(np.mean([f["metrics"]["ic"] for f in report["folds"]]))


def test_lgbm_beats_linear_on_nonlinear_signal(
    setup: tuple[Path, ModelRegistry, dict[str, Any]],
) -> None:
    data, reg, cfg = setup
    linear = train(data, cfg, reg)
    gbm = train(data, cfg | {"kind": "lgbm"}, reg)
    assert abs(_ic(linear)) < 0.3
    assert _ic(gbm) > 0.6
    assert _ic(gbm) > _ic(linear) + 0.3
    # Deterministic for a fixed seed.
    again = train(data, cfg | {"kind": "lgbm"}, reg)
    assert [f["scores"] for f in gbm["folds"]] == [f["scores"] for f in again["folds"]]
    # Registered with kind, hyperparameters and a loadable booster artifact.
    record = [m for m in reg.list_models() if m.kind == "lgbm"][0]
    assert record.hyperparameters["gbm"]["seed"] == "0"
    artifact = json.loads(reg.load_artifact(record))
    assert artifact["kind"] == "lgbm" and artifact["booster"].startswith("tree")


def test_lgbm_config_validation(setup: tuple[Path, ModelRegistry, dict[str, Any]]) -> None:
    data, reg, cfg = setup
    with pytest.raises(ValueError, match="unknown gbm parameter"):
        train(data, cfg | {"kind": "lgbm", "gbm": {"bogus": 1}}, reg)
    with pytest.raises(ValueError, match="invalid gbm"):
        train(data, cfg | {"kind": "lgbm", "gbm": {"n_estimators": 0}}, reg)
