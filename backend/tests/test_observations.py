"""Point-in-time observation store: golden and property tests (synthetic data only)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from foliosimlab.data.observations import ObservationStatus, ObservationStore
from foliosimlab.data.ports import FundamentalProvider, Observation, ProviderCapabilities


def dt(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


def obs(value: Decimal | str, observed: datetime, available: datetime, **kw: object) -> Observation:
    base: dict[str, object] = {
        "entity_id": "SYN1",
        "field": "revenue",
        "unit": "EUR",
        "source": "synthetic",
        "source_ref": "fixture",
        "fetched_at": available,
    }
    base.update(kw)
    return Observation(value=value, observed_at=observed, available_at=available, **base)  # type: ignore[arg-type]


def test_missing_on_empty_store(tmp_path: Path) -> None:
    r = ObservationStore(tmp_path).as_of("SYN1", "revenue", dt(2024, 1, 1))
    assert r.status is ObservationStatus.MISSING and r.observation is None


def test_not_available_yet_is_missing(tmp_path: Path) -> None:
    s = ObservationStore(tmp_path)
    s.append([obs(Decimal("100"), dt(2023, 12, 31), dt(2024, 2, 15))])
    assert s.as_of("SYN1", "revenue", dt(2024, 2, 14)).status is ObservationStatus.MISSING
    assert s.as_of("SYN1", "other", dt(2024, 3, 1)).status is ObservationStatus.MISSING
    assert s.as_of("SYN2", "revenue", dt(2024, 3, 1)).status is ObservationStatus.MISSING


def test_restatement_after_decision_time_is_invisible(tmp_path: Path) -> None:
    s = ObservationStore(tmp_path)
    s.append([obs(Decimal("100.5"), dt(2023, 12, 31), dt(2024, 2, 15))])
    s.append([obs(Decimal("90.25"), dt(2023, 12, 31), dt(2024, 6, 1))])
    r = s.as_of("SYN1", "revenue", dt(2024, 3, 1))
    assert r.status is ObservationStatus.OK
    assert r.observation is not None and r.observation.value == Decimal("100.5")


def test_restatement_before_decision_time_is_used(tmp_path: Path) -> None:
    s = ObservationStore(tmp_path)
    s.append([obs(Decimal("100.5"), dt(2023, 12, 31), dt(2024, 2, 15))])
    s.append([obs(Decimal("90.25"), dt(2023, 12, 31), dt(2024, 6, 1))])
    r = s.as_of("SYN1", "revenue", dt(2024, 7, 1))
    assert r.observation is not None and r.observation.value == Decimal("90.25")


def test_append_only_keeps_all_revisions(tmp_path: Path) -> None:
    s = ObservationStore(tmp_path)
    s.append([obs(Decimal("1"), dt(2023, 12, 31), dt(2024, 2, 15))])
    first = sorted(p.name for p in s.root.glob("*.parquet"))
    s.append([obs(Decimal("2"), dt(2023, 12, 31), dt(2024, 6, 1))])
    assert set(first) < {p.name for p in s.root.glob("*.parquet")}


def test_stale_when_older_than_max_age(tmp_path: Path) -> None:
    s = ObservationStore(tmp_path)
    s.append([obs(Decimal("5"), dt(2023, 12, 31), dt(2024, 2, 15))])
    r = s.as_of("SYN1", "revenue", dt(2024, 12, 31), max_age=timedelta(days=200))
    assert r.status is ObservationStatus.STALE and r.observation is not None
    assert r.observation.value == Decimal("5")  # reported, never interpolated
    ok = s.as_of("SYN1", "revenue", dt(2024, 3, 1), max_age=timedelta(days=200))
    assert ok.status is ObservationStatus.OK


def test_newer_period_wins_and_text_and_decimal_roundtrip(tmp_path: Path) -> None:
    s = ObservationStore(tmp_path)
    s.append(
        [
            obs(Decimal("1.10000000"), dt(2022, 12, 31), dt(2023, 2, 1)),
            obs(Decimal("2.5"), dt(2023, 12, 31), dt(2024, 2, 1)),
            obs("Q4", dt(2023, 12, 31), dt(2024, 2, 1), field="label"),
        ]
    )
    r = s.as_of("SYN1", "revenue", dt(2024, 3, 1))
    assert r.observation is not None and r.observation.value == Decimal("2.5")
    assert isinstance(r.observation.value, Decimal)
    t = s.as_of("SYN1", "label", dt(2024, 3, 1))
    assert t.observation is not None and t.observation.value == "Q4"


def test_naive_datetimes_rejected(tmp_path: Path) -> None:
    s = ObservationStore(tmp_path)
    with pytest.raises(ValueError):
        s.as_of("SYN1", "revenue", datetime(2024, 1, 1))
    with pytest.raises(ValueError):
        s.append([obs(Decimal("1"), datetime(2023, 1, 1), dt(2024, 1, 1))])


def test_fundamental_provider_protocol() -> None:
    class P:
        def capabilities(self) -> ProviderCapabilities:
            return ProviderCapabilities("syn", False, False, True, False, "synthetic")

        def observations(self, entity_id: str, start: object, end: object) -> list[Observation]:
            return []

    assert isinstance(P(), FundamentalProvider)


@settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    rows=st.lists(
        st.tuples(
            st.integers(0, 4),  # observed day index
            st.integers(0, 30),  # available day index
            st.integers(0, 1000),  # value
        ),
        min_size=1,
        max_size=12,
    ),
    decision=st.integers(0, 30),
)
def test_no_look_ahead(tmp_path_factory: pytest.TempPathFactory, rows, decision) -> None:  # type: ignore[no-untyped-def]
    base = dt(2024, 1, 1)
    s = ObservationStore(tmp_path_factory.mktemp("obs"))
    for i, (o, a, v) in enumerate(rows):  # one segment per row: random arrival order
        s.append(
            [
                obs(
                    Decimal(v),
                    base + timedelta(days=o),
                    base + timedelta(days=a),
                    fetched_at=base + timedelta(days=i),
                )
            ]
        )
    t = base + timedelta(days=decision)
    r = s.as_of("SYN1", "revenue", t)
    visible = [(o, a, i, v) for i, (o, a, v) in enumerate(rows) if a <= decision]
    if not visible:
        assert r.status is ObservationStatus.MISSING
        return
    assert r.observation is not None and r.observation.available_at <= t
    best = max(visible, key=lambda x: (x[0], x[1], x[2]))
    assert r.observation.value == Decimal(best[3])
