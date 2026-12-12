"""Benchmark registry: definitions are fixed (hashed and timestamped) before any result.

``benchmarks.yaml`` lists definitions (id, version, kind, instruments, rebalancing,
currency). ``BenchmarkRegistry.register`` persists each one immutably in
``benchmark_registration`` (content hash = SHA-256 over the canonical definition,
``registered_at``). A definition is identified by ``(id, version)``; changing it means a
new version, the old registration and its hash stay resolvable. Research runs reference
``(id, version)`` and are checked with :meth:`BenchmarkRegistry.verify`.

Not investment advice; a benchmark is a reference simulation, not a recommendation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import Engine, text

DEFINITIONS_FILE = Path(__file__).with_name("benchmarks.yaml")
KINDS = ("single_instrument", "passive")
REBALANCING = ("cashflow",)  # the only modelled mode; anything else is "not modelled"


class BenchmarkError(ValueError):
    """A benchmark is unknown, changed after registration, or registered too late."""


@dataclass(frozen=True, slots=True)
class BenchmarkRef:
    id: str
    version: int

    def __str__(self) -> str:
        return f"{self.id}@{self.version}"


@dataclass(frozen=True, slots=True)
class BenchmarkDefinition:
    id: str
    version: int
    kind: str
    weights: dict[str, Decimal]  # instrument id -> target weight (sums to 1)
    rebalancing: str
    currency: str

    @property
    def ref(self) -> BenchmarkRef:
        return BenchmarkRef(self.id, self.version)

    @property
    def instruments(self) -> tuple[str, ...]:
        return tuple(self.weights)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "version": self.version, "kind": self.kind,
            "instruments": sorted(self.weights),
            "weights": {k: str(v) for k, v in sorted(self.weights.items())},
            "rebalancing": self.rebalancing, "currency": self.currency,
        }  # fmt: skip

    def content_hash(self) -> str:
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def strategy(self) -> dict[str, Any]:
        """The ``sim`` strategy spec that simulates this benchmark."""
        return {"kind": "target_weights", "weights": {k: str(v) for k, v in self.weights.items()}}


def parse_definition(raw: dict[str, Any]) -> BenchmarkDefinition:
    try:
        kind = str(raw["kind"])
        if kind not in KINDS:
            raise BenchmarkError(f"benchmark kind {kind!r} is not modelled")
        rebalancing = str(raw["rebalancing"])
        if rebalancing not in REBALANCING:
            raise BenchmarkError(f"benchmark rebalancing {rebalancing!r} is not modelled")
        instruments = [str(i) for i in raw["instruments"]] if "instruments" in raw else []
        if kind == "single_instrument":
            if len(instruments) != 1:
                raise BenchmarkError("a single_instrument benchmark needs exactly one instrument")
            weights = {instruments[0]: Decimal(1)}
        else:
            weights = {str(k): Decimal(str(v)) for k, v in raw["weights"].items()}
            if instruments and set(instruments) != set(weights):
                raise BenchmarkError("instruments and weights name different instruments")
            if not weights or sum(weights.values()) != 1 or min(weights.values()) <= 0:
                raise BenchmarkError("passive weights must be positive and sum to 1")
        version = raw["version"]
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise BenchmarkError("benchmark version must be a positive integer")
        return BenchmarkDefinition(
            str(raw["id"]), version, kind, weights, rebalancing, str(raw["currency"])
        )
    except KeyError as exc:
        raise BenchmarkError(f"benchmark definition lacks {exc.args[0]!r}") from exc
    except (AttributeError, TypeError, ArithmeticError) as exc:
        raise BenchmarkError(f"invalid benchmark definition: {exc}") from exc


def load_definitions(path: Path = DEFINITIONS_FILE) -> list[BenchmarkDefinition]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("benchmarks"), list):
        raise BenchmarkError("benchmark file must have a 'benchmarks' list")
    defs = [parse_definition(b) for b in raw["benchmarks"]]
    refs = [d.ref for d in defs]
    if len(set(refs)) != len(refs):
        raise BenchmarkError("duplicate benchmark id and version")
    return defs


@dataclass(frozen=True, slots=True)
class Registration:
    definition: BenchmarkDefinition
    content_hash: str
    registered_at: datetime


class BenchmarkRegistry:
    def __init__(self, engine: Engine, definitions_file: Path | None = None) -> None:
        self._engine = engine
        self._file = definitions_file or DEFINITIONS_FILE  # looked up late (tests patch it)

    def register(self, now: datetime | None = None) -> list[tuple[BenchmarkRef, bool]]:
        """Register every definition of the file; returns ``(ref, newly_registered)``.

        Raises ``BenchmarkError`` (and registers nothing) if a registered version differs.
        """
        now = now or datetime.now(UTC)
        defs = load_definitions(self._file)
        out: list[tuple[BenchmarkRef, bool]] = []
        with self._engine.begin() as c:
            for d in defs:
                row = c.execute(
                    text(
                        "SELECT content_hash FROM benchmark_registration WHERE id=:i AND version=:v"
                    ),
                    {"i": d.id, "v": d.version},
                ).first()
                if row is None:
                    c.execute(
                        text("INSERT INTO benchmark_registration VALUES (:i,:v,:h,:d,:t)"),
                        {"i": d.id, "v": d.version, "h": d.content_hash(),
                         "d": json.dumps(d.to_dict(), sort_keys=True), "t": now.isoformat()},
                    )  # fmt: skip
                elif row[0] != d.content_hash():
                    raise BenchmarkError(
                        f"benchmark {d.ref} changed after registration; bump its version"
                    )
                out.append((d.ref, row is None))
        return out

    def get(self, ref: BenchmarkRef) -> Registration | None:
        with self._engine.connect() as c:
            row = c.execute(
                text(
                    "SELECT content_hash, definition, registered_at FROM benchmark_registration "
                    "WHERE id=:i AND version=:v"
                ),
                {"i": ref.id, "v": ref.version},
            ).first()
        if row is None:
            return None
        return Registration(
            parse_definition(json.loads(row[1])), row[0], datetime.fromisoformat(row[2])
        )

    def list(self) -> list[Registration]:
        with self._engine.connect() as c:
            rows = c.execute(
                text("SELECT id, version FROM benchmark_registration ORDER BY id, version")
            ).all()
        return [r for x in rows if (r := self.get(BenchmarkRef(x[0], x[1])))]

    def verify(self, ref: BenchmarkRef, configured_at: datetime) -> Registration:
        """The registration a run may use, or ``BenchmarkError`` with the reason.

        Fails if ``ref`` is unregistered, the stored definition no longer matches its hash,
        the definitions file changed since registration, or the registration is later than
        ``configured_at`` (the benchmark must be fixed before the run is configured).
        """
        reg = self.get(ref)
        if reg is None:
            raise BenchmarkError(f"benchmark {ref} is not registered")
        if reg.definition.content_hash() != reg.content_hash:
            raise BenchmarkError(f"benchmark {ref} stored definition does not match its hash")
        current = {d.ref: d for d in load_definitions(self._file)}.get(ref)
        if current is not None and current.content_hash() != reg.content_hash:
            raise BenchmarkError(f"benchmark {ref} changed after registration; bump its version")
        if reg.registered_at > configured_at:
            raise BenchmarkError(
                f"benchmark {ref} was registered at {reg.registered_at.isoformat()}, after the "
                f"run was configured at {configured_at.isoformat()}"
            )
        return reg
