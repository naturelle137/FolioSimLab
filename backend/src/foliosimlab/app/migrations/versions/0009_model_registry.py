"""Model registry: immutable model versions plus an append-only status log.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_STATEMENTS = [
    # Provenance row; never updated. ``hyperparameters`` and ``metrics`` are JSON.
    """CREATE TABLE model_version (
        model_id TEXT NOT NULL, version INTEGER NOT NULL, kind TEXT NOT NULL,
        hyperparameters TEXT NOT NULL, training_start TEXT NOT NULL, training_end TEXT NOT NULL,
        feature_set_id TEXT NOT NULL, benchmark_id TEXT NOT NULL, code_version TEXT NOT NULL,
        metrics TEXT NOT NULL, artifact_path TEXT NOT NULL, artifact_sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL, PRIMARY KEY (model_id, version))""",
    """CREATE TRIGGER model_version_no_update BEFORE UPDATE ON model_version
        BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END""",
    """CREATE TRIGGER model_version_no_delete BEFORE DELETE ON model_version
        BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END""",
    # Status = latest event; ``gate_results`` is JSON (name -> bool) for promotions.
    """CREATE TABLE model_status_event (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, model_id TEXT NOT NULL, version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('candidate','champion','retired')),
        gate_results TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY (model_id, version) REFERENCES model_version(model_id, version))""",
    """CREATE TRIGGER model_status_event_no_update BEFORE UPDATE ON model_status_event
        BEGIN SELECT RAISE(ABORT, 'model status events are immutable'); END""",
    """CREATE TRIGGER model_status_event_no_delete BEFORE DELETE ON model_status_event
        BEGIN SELECT RAISE(ABORT, 'model status events are immutable'); END""",
]


def upgrade() -> None:
    for s in _STATEMENTS:
        op.execute(s)


def downgrade() -> None:
    op.execute("DROP TABLE model_status_event")
    op.execute("DROP TABLE model_version")
