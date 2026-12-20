import json
import sqlite3
import threading
import zipfile
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from foliosimlab.app import backup
from foliosimlab.app.cli import main
from foliosimlab.app.db import db_path, make_engine, run_migrations
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.events import Deposit
from foliosimlab.core.instruments import Portfolio
from foliosimlab.core.money import Money


def _engine(data_dir: Path) -> Engine:
    return create_engine(f"sqlite:///{db_path(data_dir).as_posix()}")


def _seed(data_dir: Path, pid: str, amount: str) -> None:
    engine = _engine(data_dir)
    svc = LedgerService(engine)
    svc.create_portfolio(
        Portfolio(id=pid, name=pid, created_at=datetime(2024, 1, 1, tzinfo=UTC),
                  start_date=date(2024, 1, 1))
    )  # fmt: skip
    svc.record(
        [Deposit(portfolio_id=pid, event_time=datetime(2024, 1, 2, tzinfo=UTC),
                 amount=Money(D(amount), "EUR"))]
    )  # fmt: skip
    engine.dispose()


def _replay(data_dir: Path, pid: str) -> object:
    engine = _engine(data_dir)
    try:
        return LedgerService(engine).rebuild(pid)
    finally:
        engine.dispose()


def _fresh(data_dir: Path) -> Engine:
    engine = make_engine(data_dir)
    run_migrations(engine)
    return engine


def _rewrite(archive: Path, mutate: Callable[[str, bytes], bytes]) -> Path:
    out = archive.with_name("tampered.zip")
    with zipfile.ZipFile(archive) as src, zipfile.ZipFile(out, "w") as dst:
        for i in src.infolist():
            dst.writestr(i.filename, mutate(i.filename, src.read(i.filename)))
    return out


def test_round_trip_identical_replay_and_pre_restore(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _seed(d, "p1", "100.00")
    before = _replay(d, "p1")
    info = backup.create_backup(d)
    manifest = json.loads(zipfile.ZipFile(info.path).read("manifest.json"))
    assert manifest["schema_revision"] == backup.head_revision()
    assert manifest["app_version"] and set(manifest["files"]) == {"foliosimlab.sqlite"}

    _seed(d, "p2", "5.00")  # state to be replaced
    pre = backup.restore_backup(engine, d, info.path)
    assert pre is not None and pre.path.is_file()
    assert _replay(d, "p1") == before
    with _engine(d).connect() as c:
        assert c.execute(text("SELECT count(*) FROM portfolio WHERE id='p2'")).scalar() == 0
    # the pre-restore backup still holds the replaced state
    other = tmp_path / "o"
    backup.restore_backup(_fresh(other), other, pre.path)
    with _engine(other).connect() as c:
        assert c.execute(text("SELECT count(*) FROM portfolio WHERE id='p2'")).scalar() == 1


def test_cache_optional(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    (d / "market" / "bars").mkdir(parents=True)
    (d / "market" / "bars" / "x.parquet").write_bytes(b"data")
    assert "market/bars/x.parquet" not in zipfile.ZipFile(backup.create_backup(d).path).namelist()
    full = backup.create_backup(d, include_cache=True)
    (d / "market" / "bars" / "x.parquet").write_bytes(b"changed")
    backup.restore_backup(engine, d, full.path)
    assert (d / "market" / "bars" / "x.parquet").read_bytes() == b"data"


def test_corrupt_checksum_rejected(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _seed(d, "p1", "1.00")
    bad = _rewrite(
        backup.create_backup(d).path,
        lambda n, b: b + b"x" if n == "foliosimlab.sqlite" else b,
    )
    with pytest.raises(backup.BackupError) as e:
        backup.restore_backup(engine, d, bad)
    assert e.value.key == "backup.checksum_mismatch"
    assert not list(backup.backups_dir(d).glob("*pre-restore*"))  # nothing was touched


def test_newer_schema_rejected(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    info = backup.create_backup(d)

    def bump(n: str, b: bytes) -> bytes:
        if n != "manifest.json":
            return b
        m = json.loads(b)
        m["schema_revision"] = "9999"
        return json.dumps(m).encode()

    with pytest.raises(backup.BackupError) as e:
        backup.restore_backup(engine, d, _rewrite(info.path, bump))
    assert e.value.key == "backup.schema_newer"


def test_older_schema_migrated_and_pre_migration_backup(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _seed(d, "p1", "7.00")
    before = _replay(d, "p1")
    with engine.begin() as c:  # pretend the DB is one revision behind
        c.execute(text("DROP TABLE savings_plan_version"))
        c.execute(text("DROP TABLE sim_price_basis"))
        c.execute(text("DROP TABLE decision_explanation"))
        c.execute(text("DROP TABLE fact"))
        c.execute(text("DROP TABLE document_section_fts"))
        c.execute(text("DROP TABLE document_section"))
        c.execute(text("DROP TABLE document"))
        c.execute(text("DROP TABLE variant_decision"))
        c.execute(text("DROP TABLE variant_evaluation"))
        c.execute(text("DROP TABLE fund_holding"))
        c.execute(text("DROP TABLE fund_holdings_version"))
        c.execute(text("DROP TABLE model_calibration"))
        c.execute(text("DROP TABLE gate_registration"))
        c.execute(text("DROP TABLE model_status_event"))
        c.execute(text("DROP TABLE model_version"))
        c.execute(text("DROP TABLE benchmark_registration"))
        c.execute(text("DROP TABLE strategy_config_version"))
        c.execute(text("ALTER TABLE decision DROP COLUMN config_version"))
        c.execute(text("DROP TABLE scheduler_run"))
        c.execute(text("DROP TABLE setting"))
        c.execute(text("ALTER TABLE instrument DROP COLUMN dividend_country"))
        c.execute(text("ALTER TABLE instruments DROP COLUMN dividend_country"))
        c.execute(text("ALTER TABLE instruments DROP COLUMN data_from"))
        c.execute(text("ALTER TABLE instruments DROP COLUMN user_added"))
        c.execute(text("UPDATE alembic_version SET version_num='0004'"))
    old = backup.create_backup(d)
    assert old.schema_revision == "0004"
    backup.restore_backup(engine, d, old.path)
    head = backup.head_revision()
    with _engine(d).connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == head
    assert _replay(d, "p1") == before

    # automatic backup before a migration on startup
    with engine.begin() as c:
        c.execute(text("DROP TABLE savings_plan_version"))
        c.execute(text("DROP TABLE sim_price_basis"))
        c.execute(text("DROP TABLE decision_explanation"))
        c.execute(text("DROP TABLE fact"))
        c.execute(text("DROP TABLE document_section_fts"))
        c.execute(text("DROP TABLE document_section"))
        c.execute(text("DROP TABLE document"))
        c.execute(text("DROP TABLE variant_decision"))
        c.execute(text("DROP TABLE variant_evaluation"))
        c.execute(text("DROP TABLE fund_holding"))
        c.execute(text("DROP TABLE fund_holdings_version"))
        c.execute(text("DROP TABLE model_calibration"))
        c.execute(text("DROP TABLE gate_registration"))
        c.execute(text("DROP TABLE model_status_event"))
        c.execute(text("DROP TABLE model_version"))
        c.execute(text("DROP TABLE benchmark_registration"))
        c.execute(text("DROP TABLE strategy_config_version"))
        c.execute(text("ALTER TABLE decision DROP COLUMN config_version"))
        c.execute(text("DROP TABLE scheduler_run"))
        c.execute(text("DROP TABLE setting"))
        c.execute(text("ALTER TABLE instrument DROP COLUMN dividend_country"))
        c.execute(text("ALTER TABLE instruments DROP COLUMN dividend_country"))
        c.execute(text("ALTER TABLE instruments DROP COLUMN data_from"))
        c.execute(text("ALTER TABLE instruments DROP COLUMN user_added"))
        c.execute(text("UPDATE alembic_version SET version_num='0004'"))
    create_app(d)
    names = [i.name for i in backup.list_backups(d)]
    assert any("pre-migration-0004" in n for n in names)


def test_retention(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = tmp_path / "d"
    _fresh(d)
    assert backup.retention() == 5
    for _ in range(7):
        backup.create_backup(d)
    assert len(backup.list_backups(d)) == 5
    monkeypatch.setenv(backup.ENV_RETENTION, "2")
    backup.create_backup(d)
    assert len(backup.list_backups(d)) == 2


def test_unsafe_archive_rejected(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    bad = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil", b"x")
        z.writestr(
            "manifest.json",
            json.dumps({"format": 1, "app_version": "x", "schema_revision": "0001",
                        "created_at": "x", "includes_cache": False,
                        "files": {"foliosimlab.sqlite": "0", "../evil": "0"}}),
        )  # fmt: skip
    with pytest.raises(backup.BackupError):
        backup.restore_backup(engine, d, bad)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(engine, d, tmp_path / "missing.zip")


def test_backup_while_writing(tmp_path: Path) -> None:
    d = tmp_path / "d"
    _fresh(d)
    svc = LedgerService(_engine(d))
    svc.create_portfolio(
        Portfolio(id="w", name="w", created_at=datetime(2024, 1, 1, tzinfo=UTC),
                  start_date=date(2024, 1, 1))
    )  # fmt: skip

    def writer() -> None:
        for _ in range(30):
            svc.record([Deposit(portfolio_id="w", event_time=datetime(2024, 1, 2, tzinfo=UTC),
                                amount=Money(D("1.00"), "EUR"))])  # fmt: skip

    t = threading.Thread(target=writer)
    t.start()
    infos = [backup.create_backup(d) for _ in range(3)]
    t.join()
    for i in infos:
        other = tmp_path / i.name[:30]
        backup.restore_backup(_fresh(other), other, i.path)  # validates integrity + migrates
        _replay(other, "w")


def test_rest_endpoints_and_portable_dir(tmp_path: Path) -> None:
    d = tmp_path / "portable" / "data"  # portable mode resolves to <base>/data
    c = TestClient(create_app(d))
    _seed(d, "p1", "3.00")
    made = c.post("/api/backups", json={"include_cache": False})
    assert made.status_code == 201
    name = made.json()["name"]
    assert [b["name"] for b in c.get("/api/backups").json()] == [name]
    _seed(d, "p2", "1.00")
    r = c.post(f"/api/backups/{name}/restore")
    assert r.status_code == 200 and "pre-restore" in r.json()["name"]
    assert c.post("/api/backups/..%2Fx.zip/restore").status_code == 404
    assert c.post("/api/backups/nope.zip/restore").status_code == 404
    with _engine(d).connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM portfolio")).scalar() == 1


def test_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    d = tmp_path / "d"
    _fresh(d)
    _seed(d, "p1", "2.00")
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(d))
    assert main(["backup", "create"]) == 0
    path = Path(capsys.readouterr().out.strip())
    assert path.is_file()
    assert main(["backup", "list"]) == 0
    assert path.name in capsys.readouterr().out
    assert main(["backup", "restore", str(path)]) == 0
    assert main(["backup", "restore", str(tmp_path / "missing.zip")]) == 1


@pytest.mark.parametrize(
    ("release", "revision"),
    [
        ("v0.1.0", "0008"),
        ("v0.2.0-alpha", "0011"),
        ("v0.3.0-alpha", "0012"),
        ("v0.4.0-alpha", "0013"),
        ("v0.5.0-alpha", "0013"),
        ("v0.6.0-alpha", "0014"),
        ("v0.7.0-alpha", "0014"),
        ("v0.8.0-alpha", "0016"),
        ("v0.9.0", "0016"),
        ("v1.0.0", "0016"),
        ("v1.1.0", "0016"),
        ("v1.1.1", "0016"),
        ("v1.1.2", "0016"),
        ("v1.1.3", "0016"),
        ("v1.1.4", "0016"),
        ("v1.1.5", "0016"),
        ("v1.1.6", "0016"),
        ("v1.1.7", "0017"),
        ("v1.1.8", "0017"),
        ("main-after-261", "0018"),  # unreleased main with savings plan versions
        ("v1.2.0", "0019"),
        ("v1.2.1", "0019"),
    ],
)
def test_released_schema_upgrade_matrix(tmp_path: Path, release: str, revision: str) -> None:
    from alembic import command
    from alembic.config import Config

    d = tmp_path / release
    engine = make_engine(d)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(backup.__file__).parent / "migrations"))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, revision)
    _seed(d, "p1", "123.45")
    before = _replay(d, "p1")
    engine.dispose()
    _journal_mode(d, "delete")  # releases up to v1.2.1 wrote without write-ahead logging
    info = backup.migrate_with_backup(engine, d)
    if revision == backup.head_revision():
        assert info is None
        info = backup.create_backup(d)
    assert info is not None and info.schema_revision == revision
    assert backup._db_revision(db_path(d)) == backup.head_revision()
    assert _replay(d, "p1") == before
    backup.restore_backup(engine, d, info.path)
    assert _replay(d, "p1") == before
    assert backup._db_revision(db_path(d)) == backup.head_revision()
    with engine.connect() as c:
        assert c.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
    engine.dispose()
    # A clean exit leaves one file that a release without write-ahead logging can read.
    assert not (d / f"{db_path(d).name}-wal").exists()
    _journal_mode(d, "delete")


def _journal_mode(data_dir: Path, mode: str) -> None:
    with closing(sqlite3.connect(db_path(data_dir))) as con:
        assert con.execute(f"PRAGMA journal_mode={mode}").fetchone() == (mode,)


def test_failed_upgrade_leaves_original_and_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _seed(d, "p1", "42.00")
    before = _replay(d, "p1")
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num='0014'"))

    def fail(staged: Engine) -> None:
        with staged.begin() as conn:
            conn.execute(text("DROP TABLE ledger_cash"))
        raise RuntimeError("injected migration failure")

    monkeypatch.setattr(backup, "_run_migrations", fail)
    with pytest.raises(RuntimeError, match="injected"):
        backup.migrate_with_backup(engine, d)
    assert backup._db_revision(db_path(d)) == "0014"
    assert _replay(d, "p1") == before
    assert backup.list_backups(d)[0].schema_revision == "0014"


def test_newer_live_schema_rejected_without_changes(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _seed(d, "p1", "9.00")
    before = _replay(d, "p1")
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num='9999'"))
    with pytest.raises(backup.BackupError, match="Bitte FolioSimLab aktualisieren") as exc:
        run_migrations(engine)
    assert exc.value.key == "backup.schema_newer"
    assert backup._db_revision(db_path(d)) == "9999"
    assert _replay(d, "p1") == before
    assert not backup.list_backups(d)
