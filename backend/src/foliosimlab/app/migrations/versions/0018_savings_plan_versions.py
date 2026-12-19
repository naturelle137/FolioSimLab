"""Savings-plan versions: plans per instrument, changed by appending a version.

Revision ID: 0018
Revises: 0017

Existing portfolios get no row: they keep saving by ``savings_amount`` of their creation
config, which the strategy allocates, exactly as before.
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

_STATEMENTS = [
    # Append-only: a change is a new row. ``plans`` is a JSON list.
    """CREATE TABLE savings_plan_version (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id), version INTEGER NOT NULL,
        effective_from TEXT NOT NULL, created_at TEXT NOT NULL, reason TEXT NOT NULL,
        plans TEXT NOT NULL, PRIMARY KEY (portfolio_id, version))""",
    """CREATE TRIGGER savings_plan_version_no_update BEFORE UPDATE ON savings_plan_version
        BEGIN SELECT RAISE(ABORT, 'savings plan versions are immutable'); END""",
    """CREATE TRIGGER savings_plan_version_no_delete BEFORE DELETE ON savings_plan_version
        BEGIN SELECT RAISE(ABORT, 'savings plan versions are immutable'); END""",
]


def upgrade() -> None:
    for s in _STATEMENTS:
        op.execute(s)


def downgrade() -> None:
    op.execute("DROP TABLE savings_plan_version")
