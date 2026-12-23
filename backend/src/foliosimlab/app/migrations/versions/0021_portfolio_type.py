"""Portfolio type (real depot or simulation) and archive flag (#359).

``kind`` is ``real`` or ``simulation``; ``archived`` hides a portfolio from the overview and the
daily run. Existing portfolios with opening positions (a taken-over depot) become real depots.

Revision ID: 0021
Revises: 0020
"""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE portfolio ADD COLUMN kind TEXT NOT NULL DEFAULT 'simulation'")
    op.execute("ALTER TABLE portfolio ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
    op.execute(
        """UPDATE portfolio SET kind = 'real' WHERE id IN (
            SELECT portfolio_id FROM sim_portfolio
            WHERE json_array_length(json_extract(config, '$.opening_positions')) > 0)"""
    )


def downgrade() -> None:
    op.execute("ALTER TABLE portfolio DROP COLUMN archived")
    op.execute("ALTER TABLE portfolio DROP COLUMN kind")
