"""Webhook delivery log and per-project rate limits.

webhook_deliveries records every budget-alert attempt: project,
threshold, budget period, and the receiver's status code or the
error. projects.rate_limit_per_minute is an optional per-project
override (NULL = global default, 0 = unlimited for that project).

Revision ID: h9c0d1e2f3a4
Revises: g8b9c0d1e2f3
"""
from alembic import op
import sqlalchemy as sa

revision = "h9c0d1e2f3a4"
down_revision = "g8b9c0d1e2f3"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("projects", sa.Column(
        "rate_limit_per_minute", sa.Integer(), nullable=True))
    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(),
                  sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("threshold_pct", sa.Integer(), nullable=False),
        sa.Column("budget_period", sa.String(20), nullable=False,
                  server_default="none"),
        sa.Column("period", sa.String(7), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True),
                  nullable=True),
    )
    op.create_index("ix_webhook_deliveries_project_id",
                    "webhook_deliveries", ["project_id"])
    op.create_index("ix_webhook_deliveries_attempted_at",
                    "webhook_deliveries", ["attempted_at"])
    op.create_index("ix_webhook_deliveries_project_attempted",
                    "webhook_deliveries", ["project_id", "attempted_at"])
    op.create_index("ix_webhook_deliveries_attempted_id",
                    "webhook_deliveries", ["attempted_at", "id"])


def downgrade():
    op.drop_index("ix_webhook_deliveries_attempted_id",
                  table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_project_attempted",
                  table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_attempted_at",
                  table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_project_id",
                  table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")
    op.drop_column("projects", "rate_limit_per_minute")
