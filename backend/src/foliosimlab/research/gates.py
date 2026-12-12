"""Pre-registered champion-challenger promotion gates."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import Engine, text

DEFINITIONS_FILE = Path(__file__).with_name("gates.yaml")


class GateError(ValueError):
    """Invalid, changed or late gate definition or metrics."""


def load_gates(path: Path = DEFINITIONS_FILE) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or set(raw) != {
            "version",
            "min_folds",
            "required_folds",
            "ic_margin",
            "max_turnover",
            "max_drawdown_gap",
            "coverage_level",
            "coverage_tolerance",
            "coverage_min_n",
        }:
            raise GateError("invalid gate definition fields")
        for key in ("version", "min_folds", "required_folds", "coverage_min_n"):
            if type(raw[key]) is not int or raw[key] < 1:
                raise GateError(f"{key} must be a positive integer")
        if raw["required_folds"] > raw["min_folds"]:
            raise GateError("required_folds exceeds min_folds")
        for key in (
            "ic_margin",
            "max_turnover",
            "max_drawdown_gap",
            "coverage_level",
            "coverage_tolerance",
        ):
            val = Decimal(str(raw[key]))
            if not val.is_finite() or val < 0:
                raise GateError(f"{key} must be finite and nonnegative")
            raw[key] = str(val)
        return raw
    except (OSError, yaml.YAMLError, InvalidOperation, TypeError) as exc:
        raise GateError(f"invalid gate definition: {exc}") from exc


def gate_hash(gates: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(gates, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def register_gates(engine: Engine, path: Path = DEFINITIONS_FILE) -> str:
    gates = load_gates(path)
    digest = gate_hash(gates)
    with engine.begin() as c:
        row = c.execute(
            text("SELECT content_hash FROM gate_registration WHERE version=:v"),
            {"v": gates["version"]},
        ).first()
        if row and row[0] != digest:
            raise GateError("gate version changed after registration; bump its version")
        if not row:
            c.execute(
                text("INSERT INTO gate_registration VALUES (:v,:h,:d,:t)"),
                {
                    "v": gates["version"],
                    "h": digest,
                    "d": json.dumps(gates, sort_keys=True),
                    "t": datetime.now(UTC).isoformat(),
                },
            )
    return digest


def verify_gates(engine: Engine, created_at: str, path: Path = DEFINITIONS_FILE) -> dict[str, Any]:
    gates = load_gates(path)
    with engine.connect() as c:
        row = c.execute(
            text(
                "SELECT content_hash, definition, registered_at FROM gate_registration "
                "WHERE version=:v"
            ),
            {"v": gates["version"]},
        ).first()
    if not row or row[0] != gate_hash(gates) or gate_hash(json.loads(row[1])) != row[0]:
        raise GateError("gate definition is unregistered or changed")
    if datetime.fromisoformat(row[2]) >= datetime.fromisoformat(created_at):
        raise GateError("gates must be registered before model results")
    return gates


def refuse_not_pit_clean(report: dict[str, Any]) -> None:
    """Fail closed: results of models that are not point-in-time clean never enter a gate.

    A report must say ``pit_clean: true`` or omit the key (all in-repo models are clean);
    ``false`` or anything else (e.g. the Chronos-2 benchmark) is refused.
    """
    if report.get("pit_clean", True) is not True:
        raise GateError(f"not point-in-time clean ({report.get('label')}); gates refuse it")


def evaluate(
    challenger_metrics: dict[str, Any], champion_metrics: dict[str, Any], gates: dict[str, Any]
) -> dict[str, bool]:
    """Evaluate aligned fold rank IC, turnover and negative drawdown metrics; fail closed."""

    def number(value: Any) -> Decimal:
        if isinstance(value, (bool, float)):
            raise GateError("metrics must be finite decimal strings or integers")
        try:
            parsed = Decimal(value)
            if not parsed.is_finite():
                raise GateError("metrics must be finite")
            return parsed
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise GateError("invalid metric") from exc

    refuse_not_pit_clean(challenger_metrics)
    refuse_not_pit_clean(champion_metrics)
    try:
        challenger = challenger_metrics["rank_ic"]
        champion = champion_metrics["rank_ic"]
        if not isinstance(challenger, list) or not isinstance(champion, list):
            raise GateError("rank_ic must be aligned lists")
        if len(challenger) != len(champion):
            raise GateError("rank_ic folds do not align")
        ci, bi = [number(x) for x in challenger], [number(x) for x in champion]
        turnover = number(challenger_metrics["turnover"])
        dd, bd = (
            number(challenger_metrics["max_drawdown"]),
            number(champion_metrics["max_drawdown"]),
        )
        if turnover < 0 or not (-1 <= dd <= 0 and -1 <= bd <= 0):
            raise GateError("invalid turnover or drawdown")
        return {
            "min_folds": len(ci) >= gates["min_folds"],
            "rank_ic": sum(
                a >= b + Decimal(gates["ic_margin"]) for a, b in zip(ci, bi, strict=True)
            )
            >= gates["required_folds"],
            "turnover": turnover <= Decimal(gates["max_turnover"]),
            "drawdown": dd >= bd - Decimal(gates["max_drawdown_gap"]),
        }
    except KeyError as exc:
        raise GateError(f"missing metric {exc.args[0]}") from exc


def evaluate_coverage(report: dict[str, Any], gates: dict[str, Any]) -> dict[str, bool]:
    """Coverage gate on a ``calibration.coverage_report`` result; fails closed.

    Uses the pooled (all folds) rows at the gate's nominal level. Every horizon present must
    have at least ``coverage_min_n`` forecasts and conformalised coverage within
    ``coverage_tolerance`` of nominal. Returns one entry per horizon plus ``"all"``; a report
    without any pooled row at that level is a ``GateError``.
    """
    refuse_not_pit_clean(report)
    level = float(gates["coverage_level"])
    tol = float(gates["coverage_tolerance"])
    try:
        pooled = [r for r in report["coverage"] if r["fold"] is None and r["level"] == level]
        if not pooled:
            raise GateError("no pooled coverage rows at the gate level")
        result = {
            f"coverage_h{r['horizon']}": r["n"] >= gates["coverage_min_n"]
            and abs(r["conformal_coverage"] - level) <= tol
            for r in pooled
        }
    except (KeyError, TypeError) as exc:
        raise GateError(f"invalid coverage report: {exc}") from exc
    return {**result, "coverage": all(result.values())}
