"""Model enabled flag and request detail fields.

Adds models.enabled for catalogue management, and full prompt/answer,
cache type, similarity score, and fallback chain on the request log so
the dashboard can show one request in full.

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
"""
from alembic import op
import sqlalchemy as sa

revision = "e6f7a8b9c0d1"
down_revision = "d5e6f7a8b9c0"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("models", sa.Column(
        "enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("requests", sa.Column(
        "prompt_text", sa.Text(), nullable=False, server_default=""))
    op.add_column("requests", sa.Column(
        "answer_text", sa.Text(), nullable=False, server_default=""))
    op.add_column("requests", sa.Column(
        "cache_type", sa.String(20), nullable=False, server_default=""))
    op.add_column("requests", sa.Column(
        "similarity", sa.Float(), nullable=True))
    op.add_column("requests", sa.Column(
        "fallback_chain", sa.Text(), nullable=False, server_default=""))


def downgrade():
    op.drop_column("requests", "fallback_chain")
    op.drop_column("requests", "similarity")
    op.drop_column("requests", "cache_type")
    op.drop_column("requests", "answer_text")
    op.drop_column("requests", "prompt_text")
    op.drop_column("models", "enabled")
