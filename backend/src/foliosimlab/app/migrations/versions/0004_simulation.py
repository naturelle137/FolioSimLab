"""Simulation: portfolio configuration, decision records, valuation snapshots.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_STATEMENTS = [
    # Configuration is fixed at creation (JSON); ``last_day`` is the simulation clock.
    """CREATE TABLE sim_portfolio (
        portfolio_id TEXT PRIMARY KEY REFERENCES portfolio(id),
        config TEXT NOT NULL, last_day TEXT)""",
    # Append-only like the ledger.
    """CREATE TABLE decision (
        id TEXT PRIMARY KEY, portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
        day TEXT NOT NULL, ordinal INTEGER NOT NULL, kind TEXT NOT NULL,
        strategy_ref TEXT NOT NULL, outcome TEXT NOT NULL, reason_key TEXT,
        payload TEXT NOT NULL)""",
    "CREATE INDEX ix_decision_day ON decision (portfolio_id, day, ordinal)",
    """CREATE TRIGGER decision_no_update BEFORE UPDATE ON decision
        BEGIN SELECT RAISE(ABORT, 'decision records are immutable'); END""",
    """CREATE TRIGGER decision_no_delete BEFORE DELETE ON decision
        BEGIN SELECT RAISE(ABORT, 'decision records are immutable'); END""",
    # Derived (rebuildable by re-running the simulation); money as integer cents.
    """CREATE TABLE valuation_snapshot (
        portfolio_id TEXT NOT NULL, day TEXT NOT NULL, cash_cents INTEGER NOT NULL,
        positions_cents INTEGER NOT NULL, total_cents INTEGER NOT NULL,
        unpriced INTEGER NOT NULL, PRIMARY KEY (portfolio_id, day))""",
]


def upgrade() -> None:
    for s in _STATEMENTS:
        op.execute(s)


def downgrade() -> None:
    for t in ("valuation_snapshot", "decision", "sim_portfolio"):
        op.execute(f"DROP TABLE {t}")
