"""Immutable calibration reports attached to model versions."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE model_calibration (model_id TEXT NOT NULL, version INTEGER NOT NULL,
        path TEXT NOT NULL, sha256 TEXT NOT NULL, html_path TEXT NOT NULL,
        html_sha256 TEXT NOT NULL,
        PRIMARY KEY (model_id, version, sha256),
        FOREIGN KEY (model_id, version) REFERENCES model_version(model_id, version))""")
    op.execute(
        "CREATE TRIGGER model_calibration_no_update BEFORE UPDATE ON model_calibration "
        "BEGIN SELECT RAISE(ABORT, 'calibration reports are immutable'); END"
    )
    op.execute(
        "CREATE TRIGGER model_calibration_no_delete BEFORE DELETE ON model_calibration "
        "BEGIN SELECT RAISE(ABORT, 'calibration reports are immutable'); END"
    )


def downgrade() -> None:
    op.execute("DROP TABLE model_calibration")
