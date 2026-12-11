"""Settings: key/value store for user settings (disclaimer, tax profile, fee profiles).

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ``value`` is JSON; money and rates are stored as decimal strings, never floats.
    op.execute("CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def downgrade() -> None:
    op.execute("DROP TABLE setting")
