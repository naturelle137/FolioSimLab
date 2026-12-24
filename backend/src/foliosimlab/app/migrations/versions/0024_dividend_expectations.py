"""Dividends of a real depot are expectations until the broker's credit is confirmed (#401).

``dividend_expectation``: one row per due dividend of a real depot (``key`` is the action's
``data_ref``); ``status`` is ``expected``, ``confirmed`` (``booking_sequence`` = the real
dividend) or ``failed``. ``in_vorab`` = 1: the distribution of a fund is counted in the
Vorabpauschale of its year already. ``unverified`` (both expectation tables): confirmed at the
expected value, without the broker's statement.

Revision ID: 0024
Revises: 0023
"""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE savings_expectation ADD COLUMN unverified INTEGER NOT NULL DEFAULT 0")
    op.execute(
        """CREATE TABLE dividend_expectation (
            portfolio_id TEXT NOT NULL, key TEXT NOT NULL, instrument_id TEXT NOT NULL,
            due TEXT NOT NULL, gross TEXT NOT NULL, withholding TEXT NOT NULL,
            kapest TEXT NOT NULL, soli TEXT NOT NULL, kist TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'expected', booking_sequence INTEGER,
            resolved_at TEXT, unverified INTEGER NOT NULL DEFAULT 0,
            in_vorab INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (portfolio_id, key))"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE dividend_expectation")
    op.execute("ALTER TABLE savings_expectation DROP COLUMN unverified")
