"""Instruments added by the user and the first usable day of a price history (#257)."""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE instruments ADD COLUMN data_from TEXT")
    op.execute("ALTER TABLE instruments ADD COLUMN user_added INTEGER NOT NULL DEFAULT 0")


def downgrade() -> None:
    op.execute("ALTER TABLE instruments DROP COLUMN user_added")
    op.execute("ALTER TABLE instruments DROP COLUMN data_from")
