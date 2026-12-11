"""Instrument master, ticker mapping and provider error log.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "instruments",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("isin", sa.String, nullable=True, unique=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("type", sa.String, nullable=False),
        sa.Column("fund_tax_type", sa.String, nullable=True),
    )
    op.create_table(
        "instrument_tickers",
        sa.Column("instrument_id", sa.String, sa.ForeignKey("instruments.id"), primary_key=True),
        sa.Column("provider", sa.String, primary_key=True),
        sa.Column("ticker", sa.String, nullable=False),
    )
    op.create_table(
        "provider_errors",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String, nullable=False),
        sa.Column("instrument_id", sa.String, nullable=True),
        sa.Column("occurred_at", sa.String, nullable=False),
        sa.Column("message_key", sa.String, nullable=False),
        sa.Column("detail", sa.String, nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_table("provider_errors")
    op.drop_table("instrument_tickers")
    op.drop_table("instruments")
