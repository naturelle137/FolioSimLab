"""Savings plans of a real depot are expectations until the broker's execution is entered (#381).

``savings_expectation``: one row per due instalment (``key`` is the instalment's ``done`` key);
``status`` is ``expected``, ``confirmed`` (``booking_sequence`` = the real purchase) or ``failed``.
``portfolio.auto_confirm_savings``: 1 = the depot books its instalments at the simulated close, as a
simulation does (off for every depot, so real depots expect).

Revision ID: 0023
Revises: 0022
"""

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE portfolio ADD COLUMN auto_confirm_savings INTEGER NOT NULL DEFAULT 0")
    op.execute(
        """CREATE TABLE savings_expectation (
            portfolio_id TEXT NOT NULL, key TEXT NOT NULL, plan_id TEXT NOT NULL,
            instrument_id TEXT NOT NULL, due TEXT NOT NULL, amount TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'expected', booking_sequence INTEGER,
            resolved_at TEXT, PRIMARY KEY (portfolio_id, key))"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE savings_expectation")
    op.execute("ALTER TABLE portfolio DROP COLUMN auto_confirm_savings")
