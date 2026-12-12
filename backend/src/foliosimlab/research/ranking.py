"""Walk-forward cross-sectional ranking baselines; descriptive research, not advice."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import numpy as np
import yaml

from foliosimlab.data.store import MarketStore
from foliosimlab.research.features import read_snapshot
from foliosimlab.research.models import ModelRegistry
from foliosimlab.research.walkforward import Mode, SplitSpec, make_folds


def _ranks(values: list[float]) -> np.ndarray:
    a = np.asarray(values)
    return np.array([1 + np.sum(a < v) + (np.sum(a == v) - 1) / 2 for v in a])


def _metrics(scores: list[float], targets: list[float], quantile: float) -> dict[str, float] | None:
    if len(scores) < 2:
        return None
    x, y = _ranks(scores), _ranks(targets)
    x, y = x - x.mean(), y - y.mean()
    denom = np.linalg.norm(x) * np.linalg.norm(y)
    order = np.argsort(scores, kind="stable")
    n = max(1, int(len(order) * quantile))
    lo, hi = np.asarray(targets)[order[:n]], np.asarray(targets)[order[-n:]]
    return {
        "ic": float(x @ y / denom) if denom else 0.0,
        "spread": float(hi.mean() - lo.mean()),
        "hit_rate": float(np.mean(hi > 0)),
    }


def train(data_dir: Path, config: dict[str, Any], registry: ModelRegistry) -> dict[str, Any]:
    """Evaluate each fold and register its fitted artifact and provenance."""
    snapshot = str(config["snapshot_id"])
    features = list(config["features"])
    kind = config["kind"]
    horizon = int(config["horizon"])
    alpha = float(config.get("alpha", 1))
    quantile = float(config.get("quantile", 0.2))
    if kind not in {"naive", "linear"} or not features or len(set(features)) != len(features):
        raise ValueError("invalid model kind or features")
    if kind == "naive" and len(features) != 1:
        raise ValueError("naive requires exactly one feature")
    if horizon < 1 or not np.isfinite(alpha) or alpha <= 0 or not 0 < quantile <= 0.5:
        raise ValueError("invalid horizon, alpha or quantile")
    sp = config["splits"]
    splits = SplitSpec(
        Mode(sp["mode"]),
        int(sp["train_size"]),
        int(sp["test_size"]),
        int(sp["step"]) if sp.get("step") is not None else None,
        int(sp.get("purge", 0)),
        int(sp.get("embargo", 0)),
    )
    rows = read_snapshot(data_dir, snapshot)
    dates = sorted({r["decision_date"] for r in rows})
    grouped: dict[tuple[date, str], dict[str, Any]] = defaultdict(dict)
    for r in rows:
        if r["feature"] in features:
            grouped[(r["decision_date"], r["instrument_id"])][r["feature"]] = r
    if not grouped:
        raise ValueError("no requested features in snapshot")
    store = MarketStore(data_dir)
    instruments = sorted({i for _, i in grouped})
    bars: dict[str, dict[date, Decimal | None]] = {}
    for iid in instruments:
        if not any(store.bars_dir.glob("*.parquet")):
            bars[iid] = {}
            continue
        records = store._read(
            "select day, close, adj_factor from read_parquet(?) where instrument_id = ? "
            "qualify row_number() over (partition by day order by fetched_at desc, provider) = 1",
            [store._glob(store.bars_dir), iid],
        )
        bars[iid] = {
            cast(date, day): (
                cast(Decimal, close) * cast(Decimal, adj) if adj is not None else None
            )
            for day, close, adj in records
        }
    calendar = sorted({d for series in bars.values() for d in series})
    positions = {d: n for n, d in enumerate(calendar)}
    samples: dict[date, list[tuple[str, list[float], float, date]]] = defaultdict(list)
    missing: dict[date, int] = defaultdict(int)
    for (day, iid), values in sorted(grouped.items()):
        pos = positions.get(day)
        if (
            len(values) != len(features)
            or any(values[f]["status"] != "ok" or values[f]["value"] is None for f in features)
            or pos is None
            or pos + horizon >= len(calendar)
        ):
            missing[day] += 1
            continue
        end = calendar[pos + horizon]
        start_bar, end_bar = bars[iid].get(day), bars[iid].get(end)
        if start_bar is None or end_bar is None or start_bar <= 0 or end_bar <= 0:
            missing[day] += 1
            continue
        target = end_bar / start_bar - 1
        samples[day].append(
            (iid, [float(values[f]["value"]) for f in features], float(target), end)
        )
    folds = make_folds(len(dates), splits)
    if not folds:
        raise ValueError("no walk-forward folds")
    report: list[dict[str, Any]] = []
    for fold in folds:
        test_start = dates[fold.test[0]]
        training = [
            (d, row)
            for idx in fold.train
            for d in [dates[idx]]
            for row in samples[d]
            if row[3] < test_start
        ]
        if not training:
            raise ValueError("fold has no training labels available before its test window")
        x = np.asarray([row[1] for _, row in training])
        y = np.asarray([row[2] for _, row in training])
        mean, scale = x.mean(axis=0), x.std(axis=0)
        scale[scale == 0] = 1
        if kind == "linear":
            z = (x - mean) / scale
            weights = np.linalg.solve(z.T @ z + alpha * np.eye(len(features)), z.T @ (y - y.mean()))
            intercept = float(y.mean())
        else:
            mean, scale, weights, intercept = np.zeros(1), np.ones(1), np.ones(1), 0.0
        scores: list[dict[str, Any]] = []
        daily: list[dict[str, float]] = []
        for idx in fold.test:
            day = dates[idx]
            day_rows = samples[day]
            predictions = [
                float((np.asarray(row[1]) - mean) / scale @ weights + intercept) for row in day_rows
            ]
            scores.extend(
                {"date": day.isoformat(), "instrument": row[0], "score": score}
                for row, score in zip(day_rows, predictions, strict=True)
            )
            metric = _metrics(predictions, [row[2] for row in day_rows], quantile)
            if metric is not None:
                daily.append(metric)
        if not daily:
            raise ValueError("fold has no evaluable cross-sections")
        metrics = {k: float(np.mean([m[k] for m in daily])) for k in daily[0]}
        artifact = {
            "kind": kind,
            "features": features,
            "mean": mean.tolist(),
            "scale": scale.tolist(),
            "weights": weights.tolist(),
            "intercept": intercept,
        }
        record = registry.register(
            str(config["model_id"]),
            kind,
            json.dumps(artifact, sort_keys=True, separators=(",", ":")).encode(),
            hyperparameters={
                "alpha": str(alpha),
                "horizon": horizon,
                "quantile": str(quantile),
                "splits": splits.to_dict(),
            },
            training_start=min(d for d, _ in training),
            training_end=max(d for d, _ in training),
            feature_set_id=snapshot,
            benchmark_id=str(config["benchmark_id"]),
            metrics={k: Decimal(str(v)) for k, v in metrics.items()},
        )
        report.append(
            {
                "fold": fold.index,
                "model_version": record.version,
                "metrics": metrics,
                "excluded_train": sum(missing[dates[i]] for i in fold.train),
                "excluded_test": sum(missing[dates[i]] for i in fold.test),
                "scores": scores,
            }
        )
    return {"snapshot_id": snapshot, "folds": report}


def parse_config(text: str) -> dict[str, Any]:
    config = yaml.safe_load(text)
    if not isinstance(config, dict):
        raise ValueError("ranking config must be a mapping")
    return config
