"""Scheduler: run history of the background data update and paper-trading continuation.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Times are local ISO timestamps; ``detail`` is JSON (data errors, per-portfolio results).
    op.execute(
        """CREATE TABLE scheduler_run (
            id INTEGER PRIMARY KEY AUTOINCREMENT, trigger TEXT NOT NULL,
            started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '{}')"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE scheduler_run")
