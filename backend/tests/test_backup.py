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

from foliosimlab.app import backup, tax_year
from foliosimlab.app.cli import main
from foliosimlab.app.db import db_path, make_engine, run_migrations
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.app.server import create_app
from foliosimlab.core.events import Deposit
from foliosimlab.core.instruments import Portfolio
from foliosimlab.core.money import Money
from foliosimlab.data.observations import ObservationStore
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind, Observation
from foliosimlab.data.store import MarketStore
from foliosimlab.knowledge import KnowledgeStore
from test_opening import App as OpeningApp
from test_real_booking import NOW, App
from test_scheduler import Clock, FixtureProvider, _no_fx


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
        c.execute(text("DROP TABLE portfolio_shadow"))
        c.execute(text("DROP TABLE savings_expectation"))
        c.execute(text("DROP TABLE dividend_expectation"))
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
        c.execute(text("ALTER TABLE portfolio DROP COLUMN auto_confirm_savings"))
        c.execute(text("ALTER TABLE portfolio DROP COLUMN kind"))
        c.execute(text("ALTER TABLE portfolio DROP COLUMN archived"))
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
        c.execute(text("DROP TABLE portfolio_shadow"))
        c.execute(text("DROP TABLE savings_expectation"))
        c.execute(text("DROP TABLE dividend_expectation"))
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
        c.execute(text("ALTER TABLE portfolio DROP COLUMN auto_confirm_savings"))
        c.execute(text("ALTER TABLE portfolio DROP COLUMN kind"))
        c.execute(text("ALTER TABLE portfolio DROP COLUMN archived"))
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
        ("v1.2.2", "0019"),
        ("v1.2.3", "0019"),
        ("v1.2.4", "0019"),
        ("v1.2.5", "0020"),
        ("v1.2.6", "0020"),
        ("v1.2.7", "0020"),
        ("v1.2.8", "0020"),
        ("v1.2.9", "0020"),
        ("v1.3.0", "0022"),
        ("v1.4.0", "0024"),
        ("main-after-359", "0021"),  # unreleased main with the portfolio type
        ("main-after-367", "0022"),  # unreleased main with shadow alternatives
        ("main-after-381", "0023"),  # unreleased main with savings expectations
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


def test_real_depot_written_by_v1_3_0_upgrades(tmp_path: Path) -> None:
    """The fixture is the database the code of tag v1.3.0 wrote: a real depot with 6 AAA taken
    over at 20.00, two estimated dividends of 1.00 per share reinvested (#401) and one real
    deposit of 100.00. No allowance, so each dividend is 6.00 gross less KapESt 1.50 and
    Soli 0.08 = 4.42 (§ 32d Abs. 1 EStG; SolZG § 4).
    """
    d = tmp_path / "d"
    days = [date(2021, 3, 1), date(2021, 6, 1), date(2021, 9, 1)]
    store = MarketStore(d)  # prices live outside the database: the same ones v1.3.0 read
    app_bars = [Bar("AAA", day, D("30"), D(1), None, "t", f"t:{day}") for day in days]
    store.write_bars(app_bars, NOW)
    store.write_actions(
        [CorporateAction("AAA", day, CorporateActionKind.DIVIDEND, D("1.00"), "t", f"t:AAA{day}")
         for day in days[1:]], NOW,
    )  # fmt: skip
    sql = Path(__file__).parent / "fixtures" / "upgrade" / "v1.3.0_real_depot.sql"
    with closing(sqlite3.connect(db_path(d))) as con:
        con.executescript(sql.read_text(encoding="utf-8"))
        ((pid, kind),) = con.execute("SELECT id, kind FROM portfolio").fetchall()
    assert kind == "real" and backup._db_revision(db_path(d)) == "0022"

    app = App(d)  # the first start of this version: backup, migration, cancellation
    (info,) = backup.list_backups(d)
    assert info.schema_revision == "0022"

    def check(app: App) -> None:
        assert app.ledger.state(pid).positions() == {"AAA": D("6")}
        assert app.cash(pid) == D("100.00")
        out = app.client.get(f"/api/portfolios/{pid}").json()
        assert [(e["due"], e["gross"], e["net"]) for e in out["expected_dividends"]] == [
            (day.isoformat(), "6.00", "4.42") for day in days[1:]
        ]
        paid = [e for e in app.journal(pid) if e["type"] == "DividendPaid"]
        assert len(paid) == 2 and all(e["reversed_by"] for e in paid)

    check(app)
    app.run(pid)
    check(app)
    events = len(app.journal(pid))
    app.engine.dispose()
    again = App(d)  # a restart cancels nothing twice
    check(again)
    assert len(again.journal(pid)) == events
    again.engine.dispose()


def test_real_depot_written_by_v1_4_0_opens_and_is_corrected(tmp_path: Path) -> None:
    """The fixture is the database the code of tag v1.4.0 wrote: a real depot with 40 WORLD (an
    MSCI World ETF) and 100 STK (closes 50.00 and 20.00), a plan of 100.00 into WORLD from March
    to August 2021 with the first four of six executions confirmed (2 units each), one real
    dividend of 200.00 with KapESt 49.00 and Soli 2.69, a hold shadow and two concentration
    proposals. Schema 0024 is unchanged since.

    Depot: 48 x 50.00 + 100 x 20.00 + 200.00 - 49.00 - 2.69 = 4548.31.
    """
    d = tmp_path / "d"
    days = [date(2021, 3, 1), *(date(2021, m, 2) for m in range(3, 9))]
    store = MarketStore(d)  # prices live outside the database: the same ones v1.4.0 read
    for iid, close in (("STK", "20"), ("IE00B4L5Y983", "50")):
        store.write_bars(
            [Bar(iid, day, D(close), D(1), None, "t", f"t:{day}") for day in days], NOW
        )
    sql = Path(__file__).parent / "fixtures" / "upgrade" / "v1.4.0_real_depot.sql"
    with closing(sqlite3.connect(db_path(d))) as con:
        con.executescript(sql.read_text(encoding="utf-8"))
        ((pid,),) = con.execute(
            "SELECT id FROM portfolio WHERE kind='real' AND id NOT IN "
            "(SELECT shadow_id FROM portfolio_shadow)"
        ).fetchall()
    assert backup._db_revision(db_path(d)) == "0024" == backup.head_revision()

    app = OpeningApp(d)
    engine = app.app.state.engine
    assert backup.list_backups(d) == []  # nothing to migrate
    before = app.get(f"{pid}/alternatives")
    assert before["depot"]["value"] == "4548.31"
    assert [a["value"] for a in before["alternatives"]] == ["5000.00"]  # the v1.4.0 figure

    # The world ETF is no concentrated position any more (#403); the decision records stay.
    listed = app.get(f"{pid}/concentration")["items"]
    assert [i["proposal"]["payload"]["key"] for i in listed] == ["DE000SYNTH02"]
    with engine.connect() as c:
        kept = c.execute(
            text("SELECT COUNT(*) FROM decision WHERE kind='concentration_proposal'")
        ).scalar_one()
    assert kept == 2

    def daily_run() -> None:
        Scheduler(
            engine, d, lambda: (FixtureProvider([]), _no_fx()), app.app.state.update_progress,
            Clock(datetime(2021, 8, 2, 18, 5)),
        ).run("manual")  # fmt: skip
        last = max(app.client.get("/api/scheduler/runs").json(), key=lambda r: r["id"])
        errors = {e["message_key"] for e in last["detail"]["data_errors"]}
        assert "scheduler.data_update_failed" not in errors
        assert {p["status"] for p in last["detail"]["portfolios"]} == {"ok"}

    def check() -> None:
        out = app.get(f"{pid}/alternatives")
        (keep,) = out["alternatives"]
        assert (keep["value"], keep["difference"], keep["verdict"]) == ("4548.31", "0.00", "equal")
        assert keep["net_liquidation_value"] == out["depot"]["net_liquidation_value"]
        assert keep["series"] == out["depot"]["series"]

        report = tax_year.build(engine, store, pid, 2021, date(2022, 1, 3))
        assert report is not None and report.captured_from == date(2021, 3, 1)
        rows = {r.key: (r.amount, r.source) for s in report.sections for r in s.rows}
        assert rows["dividends_gross"] == (D("200.00"), "broker")
        assert rows["kapest"] == (D("49.00"), "broker")
        assert rows["soli"] == (D("2.69"), "broker")

    daily_run()
    check()
    events = len(app.ledger.events(pid))
    daily_run()  # stable
    check()
    assert len(app.ledger.events(pid)) == events
    engine.dispose()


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


T0 = datetime(2024, 3, 1, tzinfo=UTC)
TOKEN = "123456:SYNTHETIC-telegram-token"


def _imports(data_dir: Path, name: str, revenue: str) -> str:
    """Import one text document with an accepted fact and its figure; returns the document hash."""
    engine = make_engine(data_dir)
    store = KnowledgeStore(engine, data_dir)
    src = data_dir / f"{name}.txt"
    quote = f"Revenue was EUR {revenue} in 2023."
    src.write_text(quote, encoding="utf-8")
    doc, _ = store.import_document(src, name, T0)
    fact = store.propose_fact(
        document_sha256=doc.sha256, section=1, char_start=0, char_end=len(quote), quote=quote,
        field="revenue", value=D(revenue), unit="EUR", period="2023", method="manual",
    )  # fmt: skip
    store.accept(fact.id)
    ObservationStore(data_dir).append(
        [Observation(name, "revenue", D(revenue), "EUR", T0, T0, "manual", doc.sha256, T0)]
    )
    src.unlink()
    engine.dispose()
    return doc.sha256


def _knowledge(data_dir: Path, sha: str, entity: str) -> tuple[object, ...]:
    engine = make_engine(data_dir)
    try:
        store = KnowledgeStore(engine, data_dir)
        return (
            store.original(sha),
            store.documents(),
            store.search("revenue", as_of=T0),
            store.facts(),
            ObservationStore(data_dir).reference_value(entity, "revenue", T0, T0),
        )
    finally:
        engine.dispose()


def _files(data_dir: Path) -> dict[str, bytes]:
    return {
        p.relative_to(data_dir).as_posix(): p.read_bytes()
        for folder in backup.IMPORT_DIRS
        for p in (data_dir / folder).rglob("*")
        if p.is_file()
    }


@pytest.mark.parametrize("include_cache", [False, True])
def test_round_trip_keeps_documents_and_figures(tmp_path: Path, include_cache: bool) -> None:
    d, other = tmp_path / "d", tmp_path / "empty"
    _fresh(d).dispose()
    sha = _imports(d, "muster", "1234")
    before = _knowledge(d, sha, "muster")
    assert before[0] and before[2] and before[3] and before[4]
    info = backup.create_backup(d, include_cache=include_cache)
    engine = make_engine(other)  # no database yet, nothing but the archive
    backup.restore_backup(engine, other, info.path)
    assert _knowledge(other, sha, "muster") == before


def test_restore_replaces_and_pre_restore_keeps_previous_state(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _imports(d, "one", "1")
    saved = _files(d)
    info = backup.create_backup(d)
    _imports(d, "two", "2")
    current = _files(d)
    pre = backup.restore_backup(engine, d, info.path)
    assert _files(d) == saved
    assert pre is not None
    backup.restore_backup(engine, d, pre.path)
    assert _files(d) == current


def test_restore_of_empty_state_removes_later_imports(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    info = backup.create_backup(d)
    _imports(d, "one", "1")
    backup.restore_backup(engine, d, info.path)
    assert _files(d) == {}


def test_restore_without_database_removes_no_files(tmp_path: Path) -> None:
    d, other = tmp_path / "d", tmp_path / "o"
    _fresh(d).dispose()
    _imports(d, "one", "1")
    info = backup.create_backup(d)
    (other / "observations").mkdir(parents=True)
    (other / "observations" / "mine.parquet").write_bytes(b"not backed up anywhere")
    backup.restore_backup(make_engine(other), other, info.path)
    assert _files(other) == _files(d) | {"observations/mine.parquet": b"not backed up anywhere"}


def test_v1_2_2_archive_keeps_existing_files(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    info = backup.create_backup(d)  # nothing imported yet: only the database, as v1.2.2 wrote

    def as_v1_2_2(n: str, b: bytes) -> bytes:
        if n != "manifest.json":
            return b
        m = json.loads(b)
        del m["includes_imports"]
        m["app_version"] = "1.2.2"
        return json.dumps(m).encode()

    old = _rewrite(info.path, as_v1_2_2)
    _imports(d, "one", "1")
    current = _files(d)
    backup.restore_backup(engine, d, old)
    assert _files(d) == current


@pytest.mark.parametrize("folder", ["documents", "observations"])
@pytest.mark.parametrize("damage", ["tampered", "missing", "traversal", "nested", "temp"])
def test_damaged_imports_rejected(tmp_path: Path, folder: str, damage: str) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _imports(d, "one", "1")
    info = backup.create_backup(d)
    _imports(d, "two", "2")
    live = _files(d)
    (entry,) = [n for n in zipfile.ZipFile(info.path).namelist() if n.startswith(f"{folder}/")]
    leaf = entry.split("/")[1]
    renamed = {
        "traversal": f"{folder}/../{leaf}",
        "nested": f"{folder}/sub/{leaf}",
        "temp": f"{folder}/.{leaf}",
    }.get(damage)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(info.path) as src, zipfile.ZipFile(bad, "w") as dst:
        for i in src.infolist():
            name, data = i.filename, src.read(i.filename)
            if name == entry:
                if damage == "missing":
                    continue
                if damage == "tampered":
                    data += b"x"
                name = renamed or name
            elif name == "manifest.json" and renamed:
                m = json.loads(data)
                m["files"][renamed] = m["files"].pop(entry)
                data = json.dumps(m).encode()
            dst.writestr(name, data)
    with pytest.raises(backup.BackupError) as e:
        backup.restore_backup(engine, d, bad)
    assert e.value.key == (
        "backup.checksum_mismatch" if damage == "tampered" else "backup.invalid_manifest"
    )
    assert _files(d) == live
    assert not list(backup.backups_dir(d).glob("*pre-restore*"))


def test_failed_replacement_puts_files_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _imports(d, "one", "1")
    info = backup.create_backup(d)
    _imports(d, "two", "2")
    live = _files(d)
    real = backup._snapshot

    def fail(src: Path, dest: Path) -> None:
        if dest == db_path(d):
            raise OSError("disk full")
        real(src, dest)

    monkeypatch.setattr(backup, "_snapshot", fail)
    with pytest.raises(OSError, match="disk full"):
        backup.restore_backup(engine, d, info.path)
    assert _files(d) == live


def test_no_secret_in_any_archive(tmp_path: Path) -> None:
    d = tmp_path / "d"
    engine = _fresh(d)
    _imports(d, "one", "1")
    for folder in ("secrets", "cache", "features", "reports", "models"):
        (d / folder).mkdir()
        (d / folder / "telegram_token").write_text(TOKEN)
    plain = backup.create_backup(d)
    backup.create_backup(d, include_cache=True)
    backup.restore_backup(engine, d, plain.path)  # adds a pre-restore backup
    archives = list(backup.backups_dir(d).glob("*.zip"))
    assert len(archives) == 3
    for archive in archives:
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                assert n.split("/")[0] in {
                    "manifest.json", "foliosimlab.sqlite", "market", "documents", "observations"
                }  # fmt: skip
                assert TOKEN.encode() not in z.read(n)
