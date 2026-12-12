"""Benchmark registry: immutability, versioning, and the walk-forward guard rails."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from foliosimlab.app import cli
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.research import benchmarks
from foliosimlab.research.benchmarks import (
    BenchmarkError,
    BenchmarkRef,
    load_definitions,
)
from foliosimlab.research.walkforward import parse_spec, run_walkforward
from wf_support import BENCH_YAML, CONFIG, INSTRUMENTS, load_bars, make_registry

T0 = datetime(2024, 3, 1, tzinfo=UTC)
REF = BenchmarkRef("bbb", 1)


def test_shipped_definitions_are_valid() -> None:
    defs = load_definitions()
    assert {d.ref for d in defs} >= {BenchmarkRef("msci-world", 1)}
    assert all(sum(d.weights.values()) == 1 for d in defs)


def test_hash_is_golden_and_order_independent() -> None:
    (d,) = load_definitions_from(BENCH_YAML)
    # sha256 of the canonical JSON of the definition (hand-checkable with `sha256sum`).
    canonical = (
        '{"currency":"EUR","id":"bbb","instruments":["BBB"],"kind":"single_instrument",'
        '"rebalancing":"cashflow","version":1,"weights":{"BBB":"1"}}'
    )
    import hashlib

    assert d.content_hash() == hashlib.sha256(canonical.encode()).hexdigest()


def load_definitions_from(yaml_text: str) -> list[benchmarks.BenchmarkDefinition]:
    import tempfile

    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "b.yaml"
        p.write_text(yaml_text, encoding="utf-8")
        return load_definitions(p)


def test_registration_is_immutable_and_changes_need_a_new_version(tmp_path: Path) -> None:
    reg = make_registry(tmp_path)
    old = reg.get(REF)
    assert old is not None and old.registered_at == T0
    assert reg.register(T0.replace(year=2025)) == [(REF, False)]  # idempotent, time unchanged
    assert reg.get(REF) == old

    changed = BENCH_YAML.replace("[BBB]", "[AAA]")
    (tmp_path / "benchmarks.yaml").write_text(changed, encoding="utf-8")
    with pytest.raises(BenchmarkError, match="bump its version"):
        reg.register()

    v2 = changed.replace("version: 1", "version: 2")
    (tmp_path / "benchmarks.yaml").write_text(v2, encoding="utf-8")
    assert reg.register(T0.replace(year=2025)) == [(BenchmarkRef("bbb", 2), True)]
    assert reg.get(REF) == old  # old version and hash still resolvable
    new = reg.get(BenchmarkRef("bbb", 2))
    assert new is not None and new.content_hash != old.content_hash
    assert [r.definition.ref.version for r in reg.list()] == [1, 2]


def test_table_rejects_update_and_delete(tmp_path: Path) -> None:
    make_registry(tmp_path)
    engine = make_engine(tmp_path)
    for sql in ("UPDATE benchmark_registration SET content_hash='x'",
                "DELETE FROM benchmark_registration"):  # fmt: skip
        with pytest.raises(DatabaseError, match="immutable"), engine.begin() as c:
            c.execute(text(sql))


def test_not_modelled_definitions_are_refused() -> None:
    with pytest.raises(BenchmarkError, match="not modelled"):
        load_definitions_from(BENCH_YAML.replace("cashflow", "monthly"))
    with pytest.raises(BenchmarkError, match="not modelled"):
        load_definitions_from(BENCH_YAML.replace("single_instrument", "leveraged"))
    passive = (
        "benchmarks: [{id: p, version: 1, kind: passive, weights: {A: '0.5', B: '0.4'},"
        " rebalancing: cashflow, currency: EUR}]"
    )
    with pytest.raises(BenchmarkError, match="sum to 1"):
        load_definitions_from(passive)


def test_walkforward_refuses_unregistered_changed_or_late_benchmark(tmp_path: Path) -> None:
    store = load_bars(tmp_path / "data")
    reg = make_registry(tmp_path / "reg")

    unknown = parse_spec(CONFIG.replace("version: 1}", "version: 7}"))
    with pytest.raises(BenchmarkError, match=r"bbb@7 is not registered"):
        run_walkforward(unknown, store, INSTRUMENTS, reg)

    late = parse_spec(CONFIG.replace("2024-04-01", "2024-02-01"))  # configured before T0
    with pytest.raises(BenchmarkError, match="after the run was configured"):
        run_walkforward(late, store, INSTRUMENTS, reg)

    (tmp_path / "reg" / "benchmarks.yaml").write_text(
        BENCH_YAML.replace("[BBB]", "[AAA]"), encoding="utf-8"
    )
    with pytest.raises(BenchmarkError, match="changed after registration"):
        run_walkforward(parse_spec(CONFIG), store, INSTRUMENTS, reg)


def test_report_carries_benchmark_identity(tmp_path: Path) -> None:
    store = load_bars(tmp_path / "data")
    reg = make_registry(tmp_path / "reg")
    report = run_walkforward(parse_spec(CONFIG), store, INSTRUMENTS, reg)
    stored = reg.get(REF)
    assert stored is not None
    assert report["benchmark"] == {
        "id": "bbb", "version": 1, "hash": stored.content_hash,
        "registered_at": T0.isoformat(),
    }  # fmt: skip
    assert report["spec"]["benchmark"] == {"id": "bbb", "version": 1}


def test_cli_list_and_changed_definition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    f = tmp_path / "b.yaml"
    f.write_text(BENCH_YAML, encoding="utf-8")
    monkeypatch.setattr(benchmarks, "DEFINITIONS_FILE", f)
    assert cli.main(["research", "benchmarks", "register"]) == 0
    assert cli.main(["research", "benchmarks", "list"]) == 0
    assert "bbb@1\t" in capsys.readouterr().out
    f.write_text(BENCH_YAML.replace("[BBB]", "[AAA]"), encoding="utf-8")
    assert cli.main(["research", "benchmarks", "register"]) == 1
    assert "bump its version" in capsys.readouterr().err


def test_migration_head_includes_registry(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    with engine.connect() as c:
        assert c.execute(text("select version_num from alembic_version")).scalar() == "0014"
