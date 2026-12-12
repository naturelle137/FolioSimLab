"""Immutable cache of generated decision explanations (per decision, model, prompt version)."""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ``model`` is the configured LLM model that was asked; ``source`` is what was shown
    # (``llm:<model>`` or ``template`` after a rejected LLM text, with ``fallback_reason``).
    op.execute("""CREATE TABLE decision_explanation (
        decision_id TEXT NOT NULL REFERENCES decision(id), model TEXT NOT NULL,
        prompt_version INTEGER NOT NULL, source TEXT NOT NULL, sentences TEXT NOT NULL,
        fallback_reason TEXT, violations TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY (decision_id, model, prompt_version))""")
    for verb in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER decision_explanation_no_{verb.lower()} BEFORE {verb} ON "
            "decision_explanation BEGIN SELECT RAISE(ABORT, "
            "'decision_explanation rows are immutable'); END"
        )


def downgrade() -> None:
    op.execute("DROP TABLE decision_explanation")
