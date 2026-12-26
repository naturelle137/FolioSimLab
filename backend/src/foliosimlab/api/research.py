"""``/api/research``: read-only view of registered models, benchmarks and walk-forward reports.

Models and benchmarks come from ``ModelRegistry`` / ``BenchmarkRegistry``. Walk-forward
reports are the JSON files (``foliosimlab research walkforward --output``) found in
``<data_dir>/research/reports/``; unreadable files are listed, never silently dropped.
Nothing here writes; descriptive data of simulations, not investment advice.
"""

from __future__ import annotations

import json
from contextlib import suppress
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from foliosimlab.app import shadows
from foliosimlab.research.benchmarks import BenchmarkError, BenchmarkRegistry
from foliosimlab.research.forecast import FORECASTS_DIR
from foliosimlab.research.models import ModelRecord, ModelRegistry, RegistryError

router = APIRouter()
REPORTS_DIR = Path("research") / "reports"


class ModelOut(BaseModel):
    model_id: str
    version: int
    kind: str
    status: str
    training_start: date
    training_end: date
    benchmark_id: str
    feature_set_id: str
    metrics: dict[str, str]
    created_at: str


class PromotionEventOut(BaseModel):
    status: str
    gate_results: dict[str, bool]
    reason: str
    created_at: str


class ModelDetailOut(ModelOut):
    hyperparameters: dict[str, Any]
    code_version: str
    artifact_sha256: str
    history: list[PromotionEventOut]


class BenchmarkOut(BaseModel):
    id: str
    version: int
    kind: str
    instruments: list[str]
    weights: dict[str, str]
    rebalancing: str
    currency: str
    content_hash: str
    registered_at: datetime


class ReportOut(BaseModel):
    file: str
    config_hash: str
    benchmark: str | None
    feature_snapshot_id: str | None
    fold_count: int
    aggregate: dict[str, Any]
    disclaimer: str | None


class ReportsOut(BaseModel):
    reports: list[ReportOut]
    unreadable: list[str]


def _model(m: ModelRecord) -> dict[str, Any]:
    return {
        "model_id": m.model_id, "version": m.version, "kind": m.kind, "status": m.status.value,
        "training_start": m.training_start, "training_end": m.training_end,
        "benchmark_id": m.benchmark_id, "feature_set_id": m.feature_set_id,
        "metrics": m.metrics, "created_at": m.created_at,
    }  # fmt: skip


@router.get("/api/research/models")
def list_models(request: Request) -> list[ModelOut]:
    reg = ModelRegistry(request.app.state.engine, request.app.state.data_dir)
    return [ModelOut(**_model(m)) for m in reg.list_models()]


@router.get("/api/research/models/{model_id}/{version}")
def get_model(model_id: str, version: int, request: Request) -> ModelDetailOut:
    reg = ModelRegistry(request.app.state.engine, request.app.state.data_dir)
    try:
        m = reg.get(model_id, version)
    except RegistryError as exc:
        raise HTTPException(404, "research.model_not_found") from exc
    return ModelDetailOut(
        **_model(m), hyperparameters=m.hyperparameters, code_version=m.code_version,
        artifact_sha256=m.artifact_sha256,
        history=[PromotionEventOut(**e) for e in reg.history(model_id, version)],
    )  # fmt: skip


@router.get("/api/research/benchmarks")
def list_benchmarks(request: Request) -> list[BenchmarkOut]:
    engine = request.app.state.engine
    registry = BenchmarkRegistry(engine)
    if shadows.any_shadow(engine):  # alternatives run: the shipped benchmarks are in use (#402)
        with suppress(BenchmarkError):  # a changed definition: list what is registered
            registry.register()
    out = []
    for r in registry.list():
        d = r.definition.to_dict()
        out.append(BenchmarkOut(**d, content_hash=r.content_hash, registered_at=r.registered_at))
    return out


@router.get("/api/research/reports")
def list_reports(request: Request) -> ReportsOut:
    folder = request.app.state.data_dir / REPORTS_DIR
    reports: list[ReportOut] = []
    unreadable: list[str] = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            bench = raw.get("benchmark")
            snap = raw.get("feature_snapshot")
            reports.append(ReportOut(
                file=path.name, config_hash=str(raw["config_hash"]),
                benchmark=f"{bench['id']}@{bench['version']}" if bench else None,
                feature_snapshot_id=snap["snapshot_id"] if snap else None,
                fold_count=len(raw["folds"]), aggregate=raw["aggregate"],
                disclaimer=raw.get("disclaimer"),
            ))  # fmt: skip
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            unreadable.append(path.name)
    return ReportsOut(reports=reports, unreadable=unreadable)


class ForecastsOut(BaseModel):
    reports: list[dict[str, Any]]
    unreadable: list[str]


def _conformal_summary(section: dict[str, Any] | None) -> dict[str, Any] | None:
    """Pooled conformal coverage rows and gate status; ``None`` if not conformalised."""
    if section is None:
        return None
    return {
        "method": section["method"],
        "calibration_fraction": section["calibration_fraction"],
        "gate": section["gate"],
        "coverage": [r for r in section["coverage"] if r["fold"] is None],
    }


@router.get("/api/research/forecasts")
def list_forecasts(request: Request) -> ForecastsOut:
    """Quantile forecast reports (``foliosimlab research forecast train``), read-only."""
    folder = request.app.state.data_dir / FORECASTS_DIR
    reports: list[dict[str, Any]] = []
    unreadable: list[str] = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            reports.append({"file": path.name, "config_hash": raw["config_hash"],
                            "model_id": raw["model_id"], "kind": raw["kind"],
                            "quantiles": raw["quantiles"], "horizons": raw["horizons"],
                            "pit_clean": raw.get("pit_clean", True), "label": raw.get("label"),
                            "conformal": _conformal_summary(raw.get("conformal")),
                            "disclaimer": raw.get("disclaimer")})  # fmt: skip
        except (OSError, ValueError, KeyError, TypeError):
            unreadable.append(path.name)
    return ForecastsOut(reports=reports, unreadable=unreadable)
