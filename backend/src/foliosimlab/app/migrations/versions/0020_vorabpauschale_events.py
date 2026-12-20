"""Ledger event ``Vorabpauschale`` (#304): no table changes.

The revision makes versions that cannot read the event refuse the data and its backups.
"""

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
