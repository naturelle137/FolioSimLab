"""Shadow alternatives of a real depot (#367): which portfolio runs alongside which depot.

A shadow is an ordinary simulated portfolio forked from the depot's opening state; this table only
links it to its depot and names the alternative (``keep`` or ``switch:<benchmark id>@<version>``).
Shadows are advanced by the daily run and left out of overviews and messages.

Revision ID: 0022
Revises: 0021
"""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE portfolio_shadow (
            shadow_id TEXT PRIMARY KEY, source_id TEXT NOT NULL,
            alternative TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE (source_id, alternative))"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE portfolio_shadow")
