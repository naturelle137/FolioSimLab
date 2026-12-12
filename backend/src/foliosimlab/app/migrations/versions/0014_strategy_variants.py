"""Immutable strategy variant evaluations and adoption/rejection decisions."""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE variant_evaluation (
        id TEXT PRIMARY KEY, portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
        base_version INTEGER NOT NULL, created_at TEXT NOT NULL,
        gate_version INTEGER NOT NULL, gate_hash TEXT NOT NULL,
        n_trials INTEGER NOT NULL, result TEXT NOT NULL)""")
    op.execute("""CREATE TABLE variant_decision (
        id TEXT PRIMARY KEY, evaluation_id TEXT NOT NULL REFERENCES variant_evaluation(id),
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id), variant_id TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('adopted','rejected')),
        reason_key TEXT, gate_results TEXT NOT NULL, config_version INTEGER,
        created_at TEXT NOT NULL, UNIQUE (evaluation_id, variant_id, outcome))""")
    op.execute(
        "CREATE UNIQUE INDEX variant_decision_one_adoption ON variant_decision(evaluation_id) "
        "WHERE outcome='adopted'"
    )
    for table in ("variant_evaluation", "variant_decision"):
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} rows are immutable'); END"
            )


def downgrade() -> None:
    op.execute("DROP TABLE variant_decision")
    op.execute("DROP TABLE variant_evaluation")
