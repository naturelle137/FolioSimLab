"""Strategy configuration versions per portfolio; decisions reference the version.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

_STATEMENTS = [
    # Append-only: a change is a new row. ``strategy`` and ``guardrails`` are JSON.
    """CREATE TABLE strategy_config_version (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id), version INTEGER NOT NULL,
        effective_from TEXT NOT NULL, created_at TEXT NOT NULL, reason TEXT NOT NULL,
        strategy TEXT NOT NULL, guardrails TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, version))""",
    """CREATE TRIGGER strategy_config_version_no_update BEFORE UPDATE ON strategy_config_version
        BEGIN SELECT RAISE(ABORT, 'strategy config versions are immutable'); END""",
    """CREATE TRIGGER strategy_config_version_no_delete BEFORE DELETE ON strategy_config_version
        BEGIN SELECT RAISE(ABORT, 'strategy config versions are immutable'); END""",
    # Existing portfolios get version 1 from their stored creation config.
    """INSERT INTO strategy_config_version
        SELECT s.portfolio_id, 1, json_extract(s.config, '$.start_date'),
               p.created_at, 'initial',
               json_extract(s.config, '$.strategy'),
               json_object(
                 'max_position_weight', json_extract(s.config, '$.max_position_weight'),
                 'max_single_stock_weight', json_extract(s.config, '$.max_single_stock_weight'),
                 'max_direct_stock_allocation',
                 json_extract(s.config, '$.max_direct_stock_allocation'),
                 'min_cash_weight', json_extract(s.config, '$.min_cash_weight'),
                 'max_monthly_turnover', json_extract(s.config, '$.max_monthly_turnover'))
        FROM sim_portfolio s JOIN portfolio p ON p.id = s.portfolio_id""",
    "ALTER TABLE decision ADD COLUMN config_version INTEGER NOT NULL DEFAULT 1",
]


def upgrade() -> None:
    for s in _STATEMENTS:
        op.execute(s)


def downgrade() -> None:
    op.execute("ALTER TABLE decision DROP COLUMN config_version")
    op.execute("DROP TABLE strategy_config_version")
