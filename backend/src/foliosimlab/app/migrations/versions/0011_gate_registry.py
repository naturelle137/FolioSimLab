"""Immutable promotion gate registrations.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE gate_registration (version INTEGER PRIMARY KEY, content_hash TEXT NOT NULL, "
        "definition TEXT NOT NULL, registered_at TEXT NOT NULL)"
    )
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER gate_registration_no_{action.lower()} "
            f"BEFORE {action} ON gate_registration "
            "BEGIN SELECT RAISE(ABORT, 'gate registrations are immutable'); END"
        )
    op.execute("ALTER TABLE model_status_event ADD COLUMN gate_version INTEGER")
    op.execute("ALTER TABLE model_status_event ADD COLUMN gate_hash TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE model_status_event DROP COLUMN gate_hash")
    op.execute("ALTER TABLE model_status_event DROP COLUMN gate_version")
    op.execute("DROP TABLE gate_registration")
