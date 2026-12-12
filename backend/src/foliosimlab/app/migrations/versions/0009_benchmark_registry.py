"""Benchmark registry: immutable registrations with content hash and registration time.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_STATEMENTS = [
    # Append-only: a changed definition is a new version, never an update.
    """CREATE TABLE benchmark_registration (
        id TEXT NOT NULL, version INTEGER NOT NULL, content_hash TEXT NOT NULL,
        definition TEXT NOT NULL, registered_at TEXT NOT NULL,
        PRIMARY KEY (id, version))""",
    """CREATE TRIGGER benchmark_registration_no_update BEFORE UPDATE ON benchmark_registration
        BEGIN SELECT RAISE(ABORT, 'benchmark registrations are immutable'); END""",
    """CREATE TRIGGER benchmark_registration_no_delete BEFORE DELETE ON benchmark_registration
        BEGIN SELECT RAISE(ABORT, 'benchmark registrations are immutable'); END""",
]


def upgrade() -> None:
    for s in _STATEMENTS:
        op.execute(s)


def downgrade() -> None:
    op.execute("DROP TABLE benchmark_registration")
