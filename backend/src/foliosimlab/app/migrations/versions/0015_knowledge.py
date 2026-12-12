"""Knowledge layer: append-only documents, sections with FTS5, facts with source spans."""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

# Facts may only move from ``proposed`` to a final status; everything else is frozen.
FACT_FROZEN = (
    "id", "entity_id", "field", "value_decimal", "value_text", "unit", "period", "available_at",
    "document_sha256", "section_ordinal", "char_start", "char_end", "quote", "method",
    "confidence", "created_at",
)  # fmt: skip


def upgrade() -> None:
    op.execute("""CREATE TABLE document (
        sha256 TEXT PRIMARY KEY CHECK (length(sha256) = 64),
        title TEXT NOT NULL, entity_id TEXT NOT NULL, source TEXT,
        published_at TEXT, available_at TEXT NOT NULL, media_type TEXT NOT NULL,
        licence_note TEXT, size INTEGER NOT NULL, imported_at TEXT NOT NULL)""")
    op.execute("CREATE INDEX document_entity ON document(entity_id, available_at)")
    op.execute("""CREATE TABLE document_section (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_sha256 TEXT NOT NULL REFERENCES document(sha256),
        ordinal INTEGER NOT NULL, heading TEXT, text TEXT NOT NULL,
        char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
        UNIQUE (document_sha256, ordinal))""")
    op.execute(
        "CREATE VIRTUAL TABLE document_section_fts USING fts5(heading, text, "
        "content='document_section', content_rowid='id', tokenize='unicode61 remove_diacritics 2')"
    )
    op.execute(
        "CREATE TRIGGER document_section_fts_insert AFTER INSERT ON document_section BEGIN "
        "INSERT INTO document_section_fts(rowid, heading, text) "
        "VALUES (new.id, new.heading, new.text); END"
    )
    op.execute("""CREATE TABLE fact (
        id TEXT PRIMARY KEY, entity_id TEXT NOT NULL, field TEXT NOT NULL,
        value_decimal TEXT, value_text TEXT, unit TEXT, period TEXT NOT NULL,
        available_at TEXT NOT NULL,
        document_sha256 TEXT NOT NULL REFERENCES document(sha256),
        section_ordinal INTEGER NOT NULL, char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
        quote TEXT NOT NULL, method TEXT NOT NULL, confidence TEXT,
        status TEXT NOT NULL CHECK (status IN ('proposed','accepted','rejected')),
        reason_key TEXT, created_at TEXT NOT NULL, decided_at TEXT,
        CHECK ((value_decimal IS NULL) <> (value_text IS NULL)),
        CHECK (char_start >= 0 AND char_end > char_start))""")
    op.execute("CREATE INDEX fact_entity ON fact(entity_id, available_at)")
    for table in ("document", "document_section"):
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} rows are immutable'); END"
            )
    frozen = " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in FACT_FROZEN)
    op.execute(
        "CREATE TRIGGER fact_guard BEFORE UPDATE ON fact "
        f"WHEN OLD.status <> 'proposed' OR NEW.status = 'proposed' OR {frozen} "
        "BEGIN SELECT RAISE(ABORT, 'fact rows are immutable'); END"
    )
    op.execute(
        "CREATE TRIGGER fact_no_delete BEFORE DELETE ON fact "
        "BEGIN SELECT RAISE(ABORT, 'fact rows are immutable'); END"
    )


def downgrade() -> None:
    op.execute("DROP TABLE fact")
    op.execute("DROP TABLE document_section_fts")
    op.execute("DROP TABLE document_section")
    op.execute("DROP TABLE document")
