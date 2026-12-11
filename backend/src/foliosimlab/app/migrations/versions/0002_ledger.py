"""Ledger tables: portfolios, instruments, append-only events, derived state.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_STATEMENTS = [
    """CREATE TABLE portfolio (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, base_currency TEXT NOT NULL,
        created_at TEXT NOT NULL, start_date TEXT NOT NULL, strategy_ref TEXT,
        allow_negative_cash INTEGER NOT NULL)""",
    """CREATE TABLE instrument (
        id TEXT PRIMARY KEY, isin TEXT, ticker TEXT, type TEXT NOT NULL,
        currency TEXT NOT NULL, fund_type TEXT)""",
    # Economic truth. Append-only (enforced by triggers below).
    """CREATE TABLE ledger_event (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
        sequence INTEGER NOT NULL, event_time TEXT NOT NULL, type TEXT NOT NULL,
        causation_id TEXT, decision_id TEXT, data_ref TEXT, payload TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, sequence))""",
    "CREATE INDEX ix_ledger_event_time ON ledger_event (portfolio_id, event_time)",
    """CREATE TRIGGER ledger_event_no_update BEFORE UPDATE ON ledger_event
        BEGIN SELECT RAISE(ABORT, 'ledger events are immutable'); END""",
    """CREATE TRIGGER ledger_event_no_delete BEFORE DELETE ON ledger_event
        BEGIN SELECT RAISE(ABORT, 'ledger events are immutable'); END""",
    # Derived tables: rebuildable by replay. Money as integer cents.
    """CREATE TABLE ledger_cash (
        portfolio_id TEXT NOT NULL, currency TEXT NOT NULL, cents INTEGER NOT NULL,
        PRIMARY KEY (portfolio_id, currency))""",
    """CREATE TABLE ledger_lot (
        portfolio_id TEXT NOT NULL, lot_id INTEGER NOT NULL, instrument_id TEXT NOT NULL,
        acquired_at TEXT NOT NULL, quantity TEXT NOT NULL, cost_cents INTEGER NOT NULL,
        currency TEXT NOT NULL, PRIMARY KEY (portfolio_id, lot_id))""",
    """CREATE TABLE ledger_realised (
        portfolio_id TEXT NOT NULL, sell_sequence INTEGER NOT NULL, lot_id INTEGER NOT NULL,
        instrument_id TEXT NOT NULL, sold_at TEXT NOT NULL, quantity TEXT NOT NULL,
        cost_cents INTEGER NOT NULL, proceeds_cents INTEGER NOT NULL, currency TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, sell_sequence, lot_id))""",
]


def upgrade() -> None:
    for s in _STATEMENTS:
        op.execute(s)


def downgrade() -> None:
    for t in (
        "ledger_realised",
        "ledger_lot",
        "ledger_cash",
        "ledger_event",
        "instrument",
        "portfolio",
    ):
        op.execute(f"DROP TABLE {t}")
