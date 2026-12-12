"""Immutable ETF/fund holdings versions imported by the user (per fund and as_of)."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE fund_holdings_version (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        instrument_id TEXT NOT NULL REFERENCES instrument(id),
        as_of TEXT NOT NULL, source TEXT NOT NULL, file_sha256 TEXT NOT NULL,
        imported_at TEXT NOT NULL, row_count INTEGER NOT NULL,
        UNIQUE (instrument_id, as_of, file_sha256))""")
    op.execute("""CREATE TABLE fund_holding (
        version_id INTEGER NOT NULL REFERENCES fund_holdings_version(id),
        line INTEGER NOT NULL, constituent_isin TEXT, name TEXT,
        weight_percent TEXT NOT NULL, currency TEXT, sector TEXT, country TEXT,
        PRIMARY KEY (version_id, line))""")
    for table in ("fund_holdings_version", "fund_holding"):
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                "BEGIN SELECT RAISE(ABORT, 'fund holdings are immutable'); END"
            )


def downgrade() -> None:
    op.execute("DROP TABLE fund_holding")
    op.execute("DROP TABLE fund_holdings_version")
