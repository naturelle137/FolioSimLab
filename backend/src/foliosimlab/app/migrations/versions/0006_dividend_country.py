"""Source country of dividends on instrument tables (foreign withholding tax).

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE instrument ADD COLUMN dividend_country TEXT")
    op.execute("ALTER TABLE instruments ADD COLUMN dividend_country TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE instruments DROP COLUMN dividend_country")
    op.execute("ALTER TABLE instrument DROP COLUMN dividend_country")
