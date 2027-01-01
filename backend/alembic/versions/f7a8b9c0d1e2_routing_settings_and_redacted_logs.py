"""Routing settings table and nullable prompt/answer log columns.

Adds the routing_settings singleton for editable complexity thresholds
and keyword lists, seeded with the defaults that reproduce the original
built-in rules. Request prompt_text/answer_text become nullable so
LOG_PROMPTS=0 can store NULL instead of the text.

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
"""
import json

from alembic import op
import sqlalchemy as sa

revision = "f7a8b9c0d1e2"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None

DEFAULT_STRONG_KEYWORDS = [
    "prove", "derive", "optimize", "optimise", "architect", "debug",
    "refactor", "algorithm", "complexity", "step by step", "multi-step",
    "trade-off", "trade-offs", "tradeoff", "tradeoffs",
    "compare and contrast", "integral", "derivative", "probability",
    "equation",
]


def upgrade():
    routing_settings = op.create_table(
        "routing_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("long_prompt_chars", sa.Integer(), nullable=False),
        sa.Column("medium_prompt_chars", sa.Integer(), nullable=False),
        sa.Column("multi_question_count", sa.Integer(), nullable=False),
        sa.Column("strong_score_threshold", sa.Integer(), nullable=False),
        sa.Column("strong_keywords", sa.Text(), nullable=False),
        sa.Column("cheap_keywords", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.bulk_insert(routing_settings, [{
        "id": 1,
        "long_prompt_chars": 600,
        "medium_prompt_chars": 240,
        "multi_question_count": 3,
        "strong_score_threshold": 2,
        "strong_keywords": json.dumps(DEFAULT_STRONG_KEYWORDS),
        "cheap_keywords": json.dumps([]),
        "updated_at": None,
    }])
    with op.batch_alter_table("requests") as batch:
        batch.alter_column("prompt_text", existing_type=sa.Text(),
                           nullable=True)
        batch.alter_column("answer_text", existing_type=sa.Text(),
                           nullable=True)


def downgrade():
    with op.batch_alter_table("requests") as batch:
        batch.alter_column("answer_text", existing_type=sa.Text(),
                           nullable=False)
        batch.alter_column("prompt_text", existing_type=sa.Text(),
                           nullable=False)
    op.drop_table("routing_settings")
