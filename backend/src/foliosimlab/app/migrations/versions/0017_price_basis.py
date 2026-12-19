"""Closes each simulation run could read, for point-in-time counterfactual replay (#246)."""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE sim_price_basis (
        portfolio_id TEXT NOT NULL REFERENCES sim_portfolio(portfolio_id),
        instrument_id TEXT NOT NULL, closes TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, instrument_id))""")


def downgrade() -> None:
    op.execute("DROP TABLE sim_price_basis")
