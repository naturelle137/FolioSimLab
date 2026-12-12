"""Point-in-time observation store: append-only Parquet, queried through DuckDB.

Layout: ``<data_dir>/observations/<uuid>.parquet``; every ``append`` writes a new
immutable segment, nothing is rewritten. A restatement is a row with the same
``(entity_id, field, observed_at)`` and a later ``available_at``. ``as_of`` only
sees rows with ``available_at <= decision_time`` and never interpolates.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from foliosimlab.data.ports import Observation

_TS = pa.timestamp("us", tz="UTC")
OBSERVATION_SCHEMA = pa.schema(
    [
        ("entity_id", pa.string()),
        ("field", pa.string()),
        ("value", pa.string()),  # Decimal as exact string, or free text
        ("value_type", pa.string()),  # "decimal" | "text"
        ("unit", pa.string()),
        ("observed_at", _TS),
        ("available_at", _TS),
        ("source", pa.string()),
        ("source_ref", pa.string()),
        ("fetched_at", _TS),
    ]
)


class ObservationStatus(StrEnum):
    OK = "ok"  # latest observation is within max_age (or no max_age given)
    STALE = "stale"  # latest visible observation is older than max_age
    MISSING = "missing"  # nothing available at decision_time


@dataclass(frozen=True)
class ObservationResult:
    status: ObservationStatus
    decision_time: datetime
    observation: Observation | None = None
    age: timedelta | None = None


def _utc(ts: datetime, name: str) -> datetime:
    if ts.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return ts.astimezone(UTC)


class ObservationStore:
    def __init__(self, data_dir: Path) -> None:
        self.root = data_dir / "observations"

    def append(self, observations: Sequence[Observation]) -> int:
        """Append observations as a new immutable segment; existing files are untouched."""
        if not observations:
            return 0
        rows = []
        for o in observations:
            if isinstance(o.value, Decimal):
                if not o.value.is_finite():
                    raise ValueError(f"non-finite value: {o.value}")
                value, vtype = str(o.value), "decimal"
            elif isinstance(o.value, str):
                value, vtype = o.value, "text"
            else:
                raise TypeError(f"value must be Decimal or str, got {type(o.value).__name__}")
            rows.append(
                {
                    "entity_id": o.entity_id,
                    "field": o.field,
                    "value": value,
                    "value_type": vtype,
                    "unit": o.unit,
                    "observed_at": _utc(o.observed_at, "observed_at"),
                    "available_at": _utc(o.available_at, "available_at"),
                    "source": o.source,
                    "source_ref": o.source_ref,
                    "fetched_at": _utc(o.fetched_at, "fetched_at"),
                }
            )
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / f".{uuid.uuid4().hex}.tmp"
        pq.write_table(pa.Table.from_pylist(rows, schema=OBSERVATION_SCHEMA), tmp)
        tmp.rename(self.root / f"{uuid.uuid4().hex}.parquet")
        return len(rows)

    def latest_values(self, entity_id: str, field: str) -> dict[datetime, Decimal | str]:
        """Latest known value per ``observed_at`` (any ``available_at``), for dedup."""
        if not any(self.root.glob("*.parquet")):
            return {}
        with duckdb.connect(":memory:") as con:
            rows = con.execute(
                "select observed_at, value, value_type from read_parquet(?)"
                " where entity_id = ? and field = ?"
                " qualify row_number() over (partition by observed_at"
                " order by available_at desc, fetched_at desc) = 1",
                [str(self.root / "*.parquet"), entity_id, field],
            ).fetchall()
        return {o.astimezone(UTC): Decimal(v) if vt == "decimal" else v for o, v, vt in rows}

    def reference_value(
        self, entity_id: str, field: str, observed_at: datetime, available_by: datetime
    ) -> Observation | None:
        """Latest non-LLM observation for exactly ``observed_at`` known by ``available_by``."""
        if not any(self.root.glob("*.parquet")):
            return None
        with duckdb.connect(":memory:") as con:
            rows = con.execute(
                "select entity_id, field, value, value_type, unit, observed_at, available_at,"
                " source, source_ref, fetched_at from read_parquet(?)"
                " where entity_id = ? and field = ? and observed_at = ? and available_at <= ?"
                " and value_type = 'decimal' and source not like 'llm:%'"
                " order by available_at desc, fetched_at desc limit 1",
                [
                    str(self.root / "*.parquet"), entity_id, field,
                    _utc(observed_at, "observed_at"), _utc(available_by, "available_by"),
                ],
            ).fetchall()  # fmt: skip
        if not rows:
            return None
        e, f, v, _, unit, obs_at, avail, src, ref, fetched = rows[0]
        return Observation(
            e, f, Decimal(v), unit, obs_at.astimezone(UTC), avail.astimezone(UTC), src, ref,
            fetched.astimezone(UTC),
        )  # fmt: skip

    def as_of(
        self,
        entity_id: str,
        field: str,
        decision_time: datetime,
        max_age: timedelta | None = None,
    ) -> ObservationResult:
        """Latest observation known at ``decision_time`` (latest revision wins).

        Picks the greatest ``observed_at`` among rows with
        ``available_at <= decision_time``, then its latest ``available_at``
        (ties: latest ``fetched_at``). ``stale`` if older than ``max_age``.
        """
        t = _utc(decision_time, "decision_time")
        if not any(self.root.glob("*.parquet")):
            return ObservationResult(ObservationStatus.MISSING, t)
        with duckdb.connect(":memory:") as con:
            rows = con.execute(
                "select entity_id, field, value, value_type, unit, observed_at, available_at,"
                " source, source_ref, fetched_at from read_parquet(?)"
                " where entity_id = ? and field = ? and available_at <= ?"
                " order by observed_at desc, available_at desc, fetched_at desc limit 1",
                [str(self.root / "*.parquet"), entity_id, field, t],
            ).fetchall()
        if not rows:
            return ObservationResult(ObservationStatus.MISSING, t)
        e, f, v, vt, unit, obs_at, avail, src, ref, fetched = rows[0]
        obs = Observation(
            entity_id=e,
            field=f,
            value=Decimal(v) if vt == "decimal" else v,
            unit=unit,
            observed_at=obs_at.astimezone(UTC),
            available_at=avail.astimezone(UTC),
            source=src,
            source_ref=ref,
            fetched_at=fetched.astimezone(UTC),
        )
        age = t - obs.observed_at
        stale = max_age is not None and age > max_age
        return ObservationResult(
            ObservationStatus.STALE if stale else ObservationStatus.OK, t, obs, age
        )
