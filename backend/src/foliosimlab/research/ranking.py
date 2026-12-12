"""Walk-forward cross-sectional ranking baselines; descriptive research, not advice."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import numpy as np
import yaml

from foliosimlab.data.store import MarketStore
from foliosimlab.research.features import read_snapshot
from foliosimlab.research.models import ModelRegistry
from foliosimlab.research.walkforward import Mode, SplitSpec, make_folds

GBM_DEFAULTS: dict[str, Any] = {
    "n_estimators": 100,
    "learning_rate": 0.1,
    "num_leaves": 7,
    "min_child_samples": 5,
    "seed": 0,
}


def _gbm_params(config: dict[str, Any]) -> dict[str, Any]:
    params = GBM_DEFAULTS | dict(config.get("gbm") or {})
    if set(params) != set(GBM_DEFAULTS):
        raise ValueError("unknown gbm parameter")
    ok = (
        int(params["n_estimators"]) >= 1
        and 0 < float(params["learning_rate"]) <= 1
        and int(params["num_leaves"]) >= 2
        and int(params["min_child_samples"]) >= 1
    )
    if not ok:
        raise ValueError("invalid gbm parameters")
    return params


def _fit_gbm(x: np.ndarray, y: np.ndarray, params: dict[str, Any]) -> str:
    """Fit a LightGBM (MIT) regressor deterministically; return its text dump."""
    try:
        import lightgbm as lgb
    except ImportError as exc:  # optional extra `gbm`
        raise ValueError(
            "kind 'lgbm' needs the optional extra: pip install foliosimlab[gbm]"
        ) from exc
    booster = lgb.train(
        {
            "objective": "regression",
            "learning_rate": float(params["learning_rate"]),
            "num_leaves": int(params["num_leaves"]),
            "min_data_in_leaf": int(params["min_child_samples"]),
            "seed": int(params["seed"]),
            "deterministic": True,
            "force_row_wise": True,
            "num_threads": 1,
            "verbosity": -1,
        },
        lgb.Dataset(x, label=y),
        num_boost_round=int(params["n_estimators"]),
    )
    return str(booster.model_to_string())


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


Label = Callable[[date, str, datetime | None], tuple[float, date] | None]


def load_panel(
    data_dir: Path, snapshot: str, features: list[str], horizon: int
) -> tuple[list[date], dict[date, list[tuple[str, list[float]]]], dict[date, int], Label]:
    """Decision dates, complete feature rows, missing counts and the forward-return label.

    ``label(day, instrument, cutoff)`` reads bars point-in-time: only versions fetched
    before ``cutoff`` (``None``: latest) count; it returns ``(return, end_day)`` or ``None``.
    """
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
    bars: dict[str, dict[date, list[tuple[datetime, str, Decimal | None]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    if any(store.bars_dir.glob("*.parquet")):
        records = store._read(
            "select instrument_id, day, close, adj_factor, fetched_at, provider "
            "from read_parquet(?) order by fetched_at desc, provider",
            [store._glob(store.bars_dir)],
        )
        for iid, day, close, adj, fetched_at, provider in records:
            if iid in instruments:
                value = cast(Decimal, close) * cast(Decimal, adj) if adj is not None else None
                bars[iid][cast(date, day)].append(
                    (cast(datetime, fetched_at), cast(str, provider), value)
                )
    calendar = sorted({d for series in bars.values() for d in series})
    positions = {d: n for n, d in enumerate(calendar)}
    samples: dict[date, list[tuple[str, list[float]]]] = defaultdict(list)
    missing: dict[date, int] = defaultdict(int)
    for (day, iid), values in sorted(grouped.items()):
        if len(values) != len(features) or any(
            values[f]["status"] != "ok" or values[f]["value"] is None for f in features
        ):
            missing[day] += 1
            continue
        samples[day].append((iid, [float(values[f]["value"]) for f in features]))

    def label(day: date, iid: str, cutoff: datetime | None) -> tuple[float, date] | None:
        pos = positions.get(day)
        if pos is None or pos + horizon >= len(calendar):
            return None
        end = calendar[pos + horizon]
        prices = []
        for bar_day in (day, end):
            candidates = bars[iid].get(bar_day, [])
            price = next(
                (v for fetched, _, v in candidates if cutoff is None or fetched < cutoff), None
            )
            if price is None or price <= 0:
                return None
            prices.append(price)
        return float(prices[1] / prices[0] - 1), end

    return dates, samples, missing, label


def train(data_dir: Path, config: dict[str, Any], registry: ModelRegistry) -> dict[str, Any]:
    """Evaluate each fold and register its fitted artifact and provenance."""
    snapshot = str(config["snapshot_id"])
    features = list(config["features"])
    kind = config["kind"]
    horizon = int(config["horizon"])
    alpha = float(config.get("alpha", 1))
    quantile = float(config.get("quantile", 0.2))
    if (
        kind not in {"naive", "linear", "lgbm"}
        or not features
        or len(set(features)) != len(features)
    ):
        raise ValueError("invalid model kind or features")
    if kind == "naive" and len(features) != 1:
        raise ValueError("naive requires exactly one feature")
    if horizon < 1 or not np.isfinite(alpha) or alpha <= 0 or not 0 < quantile <= 0.5:
        raise ValueError("invalid horizon, alpha or quantile")
    gbm = _gbm_params(config) if kind == "lgbm" else None
    sp = config["splits"]
    splits = SplitSpec(
        Mode(sp["mode"]),
        int(sp["train_size"]),
        int(sp["test_size"]),
        int(sp["step"]) if sp.get("step") is not None else None,
        int(sp.get("purge", 0)),
        int(sp.get("embargo", 0)),
    )
    dates, samples, missing, label = load_panel(data_dir, snapshot, features, horizon)
    folds = make_folds(len(dates), splits)
    if not folds:
        raise ValueError("no walk-forward folds")
    report: list[dict[str, Any]] = []
    for fold in folds:
        test_start = dates[fold.test[0]]
        cutoff = datetime.combine(test_start, time.min, tzinfo=UTC)
        training = []
        excluded_train = sum(missing[dates[i]] for i in fold.train)
        for idx in fold.train:
            day = dates[idx]
            for row in samples[day]:
                target = label(day, row[0], cutoff)
                if target is None or target[1] >= test_start:
                    excluded_train += 1
                else:
                    training.append((day, row, target[0]))
        if not training:
            raise ValueError("fold has no training labels available before its test window")
        x = np.asarray([row[1] for _, row, _ in training])
        y = np.asarray([target for _, _, target in training])
        mean, scale = x.mean(axis=0), x.std(axis=0)
        scale[scale == 0] = 1
        booster: Any = None
        if kind == "lgbm":
            import lightgbm as lgb

            assert gbm is not None
            dump = _fit_gbm(x, y, gbm)
            booster = lgb.Booster(model_str=dump)
            mean, scale, weights, intercept = np.zeros(1), np.ones(1), np.zeros(1), 0.0
        elif kind == "linear":
            z = (x - mean) / scale
            weights = np.linalg.solve(z.T @ z + alpha * np.eye(len(features)), z.T @ (y - y.mean()))
            intercept = float(y.mean())
        else:
            mean, scale, weights, intercept = np.zeros(1), np.ones(1), np.ones(1), 0.0
        scores: list[dict[str, Any]] = []
        daily: list[dict[str, float]] = []
        excluded_test = sum(missing[dates[i]] for i in fold.test)
        for idx in fold.test:
            day = dates[idx]
            day_rows = samples[day]
            if booster is not None and day_rows:
                predictions = [
                    float(v) for v in booster.predict(np.asarray([r[1] for r in day_rows]))
                ]
            else:
                predictions = [
                    float((np.asarray(row[1]) - mean) / scale @ weights + intercept)
                    for row in day_rows
                ]
            scores.extend(
                {"date": day.isoformat(), "instrument": row[0], "score": score}
                for row, score in zip(day_rows, predictions, strict=True)
            )
            evaluated = [
                (score, label(day, row[0], None))
                for row, score in zip(day_rows, predictions, strict=True)
            ]
            excluded_test += sum(target is None for _, target in evaluated)
            metric = _metrics(
                [score for score, target in evaluated if target is not None],
                [target[0] for _, target in evaluated if target is not None],
                quantile,
            )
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
        if booster is not None:
            artifact["booster"] = dump
        record = registry.register(
            str(config["model_id"]),
            kind,
            json.dumps(artifact, sort_keys=True, separators=(",", ":")).encode(),
            hyperparameters={
                "alpha": str(alpha),
                **({"gbm": {k: str(v) for k, v in gbm.items()}} if gbm else {}),
                "horizon": horizon,
                "quantile": str(quantile),
                "splits": splits.to_dict(),
            },
            training_start=min(d for d, _, _ in training),
            training_end=max(d for d, _, _ in training),
            feature_set_id=snapshot,
            benchmark_id=str(config["benchmark_id"]),
            metrics={k: Decimal(str(v)) for k, v in metrics.items()},
        )
        report.append(
            {
                "fold": fold.index,
                "model_version": record.version,
                "metrics": metrics,
                "excluded_train": excluded_train,
                "excluded_test": excluded_test,
                "scores": scores,
            }
        )
    return {"snapshot_id": snapshot, "folds": report}


def parse_config(text: str) -> dict[str, Any]:
    config = yaml.safe_load(text)
    if not isinstance(config, dict):
        raise ValueError("ranking config must be a mapping")
    return config
