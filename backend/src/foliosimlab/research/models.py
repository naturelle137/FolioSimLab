"""Model registry with provenance.

A registered model version records what produced it (kind, hyperparameters,
training window, feature set, benchmark, code version, metrics) and points to
an immutable artifact file ``<data_dir>/models/<model_id>/v<version>.bin`` whose
sha256 is stored and re-verified on every load. Registering never overwrites:
versions are numbered per ``model_id`` and DB triggers forbid updates/deletes.
Status (``candidate|champion|retired``) is an append-only event log; the latest
event is the current status. ``promote`` records a promotion only when every
gate result passed; the gates themselves are defined elsewhere.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab import __version__

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class RegistryError(ValueError):
    """Invalid registry operation."""


class ArtifactError(RegistryError):
    """Artifact missing or its sha256 does not match the registered one."""


class PromotionRefused(RegistryError):
    """Gate results missing or not all passed."""


class ModelStatus(StrEnum):
    CANDIDATE = "candidate"
    CHAMPION = "champion"
    RETIRED = "retired"


@dataclass(frozen=True, slots=True)
class ModelRecord:
    model_id: str
    version: int
    kind: str
    hyperparameters: dict[str, Any]
    training_start: date
    training_end: date
    feature_set_id: str
    benchmark_id: str
    code_version: str
    metrics: dict[str, Any]
    artifact_path: str  # relative to the data dir, POSIX separators
    artifact_sha256: str
    created_at: str
    status: ModelStatus


def code_version() -> str:
    """``git describe`` when run from a checkout, else the package version."""
    try:
        out = subprocess.run(
            ["git", "describe", "--always", "--dirty", "--tags"],
            cwd=Path(__file__).parent, capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()  # fmt: skip
        if out:
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    return __version__


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _metric(v: Any) -> Any:
    if isinstance(v, list):
        return [_metric(x) for x in v]
    if isinstance(v, float):
        raise RegistryError("metrics must be Decimal, never float")
    return str(Decimal(v))


class ModelRegistry:
    def __init__(self, engine: Engine, data_dir: Path) -> None:
        self._engine = engine
        self._dir = data_dir

    def register(
        self, model_id: str, kind: str, artifact: bytes, *,
        hyperparameters: Mapping[str, Any], training_start: date, training_end: date,
        feature_set_id: str, benchmark_id: str, metrics: Mapping[str, Any],
        code_ver: str | None = None,
    ) -> ModelRecord:  # fmt: skip
        """Store a new candidate version; never touches an existing artifact."""
        if not _ID.match(model_id):
            raise RegistryError(f"invalid model id {model_id!r}")
        if training_end < training_start:
            raise RegistryError("training window ends before it starts")
        sha = hashlib.sha256(artifact).hexdigest()
        with self._engine.begin() as c:
            version = c.execute(
                text("SELECT COALESCE(MAX(version),0)+1 FROM model_version WHERE model_id=:m"),
                {"m": model_id},
            ).scalar_one()
            rel = f"models/{model_id}/v{version}.bin"
            path = self._dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:  # refuses to overwrite an existing file
                f.write(artifact)
            now = _now()
            c.execute(
                text("INSERT INTO model_version VALUES "
                     "(:m,:v,:k,:h,:ts,:te,:f,:b,:cv,:me,:p,:s,:c)"),
                {"m": model_id, "v": version, "k": kind,
                 "h": json.dumps(hyperparameters, sort_keys=True, default=str),
                 "ts": training_start.isoformat(), "te": training_end.isoformat(),
                 "f": feature_set_id, "b": benchmark_id, "cv": code_ver or code_version(),
                 "me": json.dumps({k: _metric(v) for k, v in metrics.items()}, sort_keys=True),
                 "p": rel, "s": sha, "c": now},
            )  # fmt: skip
            self._event(c, model_id, version, ModelStatus.CANDIDATE, {}, "registered", now)
        return self.get(model_id, version)

    @staticmethod
    def _event(c: Any, mid: str, ver: int, st: ModelStatus, gates: Mapping[str, bool],
               reason: str, now: str, gate_version: int | None = None,
               gate_hash: str | None = None) -> None:  # fmt: skip
        c.execute(
            text("INSERT INTO model_status_event (model_id,version,status,gate_results,reason,"
                 "created_at,gate_version,gate_hash) VALUES (:m,:v,:s,:g,:r,:c,:gv,:gh)"),
            {"m": mid, "v": ver, "s": st.value, "g": json.dumps(dict(gates), sort_keys=True),
             "r": reason, "c": now, "gv": gate_version, "gh": gate_hash},
        )  # fmt: skip

    _SELECT = (
        "SELECT v.*, (SELECT status FROM model_status_event e WHERE e.model_id=v.model_id "
        "AND e.version=v.version ORDER BY seq DESC LIMIT 1) AS status FROM model_version v"
    )

    @staticmethod
    def _record(r: Any) -> ModelRecord:
        return ModelRecord(
            r.model_id, r.version, r.kind, json.loads(r.hyperparameters),
            date.fromisoformat(r.training_start), date.fromisoformat(r.training_end),
            r.feature_set_id, r.benchmark_id, r.code_version, json.loads(r.metrics),
            r.artifact_path, r.artifact_sha256, r.created_at, ModelStatus(r.status),
        )  # fmt: skip

    def get(self, model_id: str, version: int) -> ModelRecord:
        with self._engine.connect() as c:
            r = c.execute(text(f"{self._SELECT} WHERE model_id=:m AND version=:v"),
                          {"m": model_id, "v": version}).first()  # fmt: skip
        if r is None:
            raise RegistryError(f"unknown model {model_id}@{version}")
        return self._record(r)

    def list_models(self, model_id: str | None = None) -> list[ModelRecord]:
        sql = f"{self._SELECT} WHERE (:m IS NULL OR model_id=:m) ORDER BY model_id, version"
        with self._engine.connect() as c:
            return [self._record(r) for r in c.execute(text(sql), {"m": model_id}).all()]

    def history(self, model_id: str, version: int) -> list[dict[str, Any]]:
        self.get(model_id, version)
        with self._engine.connect() as c:
            rows = c.execute(
                text("SELECT status,gate_results,reason,created_at,gate_version,gate_hash "
                     "FROM model_status_event "
                     "WHERE model_id=:m AND version=:v ORDER BY seq"),
                {"m": model_id, "v": version},
            ).all()  # fmt: skip
        return [{"status": r.status, "gate_results": json.loads(r.gate_results),
                 "reason": r.reason, "created_at": r.created_at, "gate_version": r.gate_version,
                 "gate_hash": r.gate_hash} for r in rows]  # fmt: skip

    def load_artifact(self, model: ModelRecord) -> bytes:
        """Artifact bytes, verified against the registered sha256."""
        try:
            data = (self._dir / model.artifact_path).read_bytes()
        except OSError as exc:
            raise ArtifactError(f"artifact of {model.model_id}@{model.version} unreadable") from exc
        if hashlib.sha256(data).hexdigest() != model.artifact_sha256:
            raise ArtifactError(f"artifact of {model.model_id}@{model.version} was modified")
        return data

    def promote(self, model: ModelRecord, gate_results: Mapping[str, bool],
                reason: str = "promoted", *, gate_version: int | None = None,
                gate_hash: str | None = None) -> ModelRecord:  # fmt: skip
        """Make ``model`` champion (retiring the current one) iff every gate passed."""
        from foliosimlab.research.gates import GateError, verify_gates
        from foliosimlab.research.gates import gate_hash as hash_gates

        try:
            definition = verify_gates(
                self._engine, self.get(model.model_id, model.version).created_at
            )
        except GateError as exc:
            raise PromotionRefused(str(exc)) from exc
        if (
            gate_version != definition["version"]
            or gate_hash != hash_gates(definition)
            or set(gate_results) != {"min_folds", "rank_ic", "turnover", "drawdown"}
        ):
            raise PromotionRefused("gate version, hash or results do not match registered gates")
        failed = sorted(g for g, ok in gate_results.items() if ok is not True)
        if failed:
            raise PromotionRefused(f"gates not passed: {', '.join(failed)}")
        with self._engine.begin() as c:
            now = _now()
            if self.get(model.model_id, model.version).status is not ModelStatus.CANDIDATE:
                raise RegistryError("only a candidate can be promoted")
            for r in c.execute(text(f"{self._SELECT} WHERE model_id=:m"), {"m": model.model_id}):
                if r.status == ModelStatus.CHAMPION:
                    self._event(c, r.model_id, r.version, ModelStatus.RETIRED, {},
                                f"superseded by v{model.version}", now)  # fmt: skip
            self._event(c, model.model_id, model.version, ModelStatus.CHAMPION,
                        gate_results, reason, now, gate_version, gate_hash)  # fmt: skip
        return self.get(model.model_id, model.version)

    def retire(self, model: ModelRecord, reason: str) -> ModelRecord:
        if self.get(model.model_id, model.version).status is ModelStatus.RETIRED:
            raise RegistryError("model already retired")
        with self._engine.begin() as c:
            self._event(c, model.model_id, model.version, ModelStatus.RETIRED, {}, reason, _now())
        return self.get(model.model_id, model.version)
