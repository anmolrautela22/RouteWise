"""Project webhook URL and budget-alert delivery flags.

Revision ID: d5e6f7a8b9c0
Revises: c4e5f6a7b8c9
"""
from alembic import op
import sqlalchemy as sa

revision = "d5e6f7a8b9c0"
down_revision = "c4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("projects", sa.Column("webhook_url", sa.String(500),
                                        nullable=True))
    op.add_column("projects", sa.Column(
        "budget_alert_80_sent", sa.Boolean(), nullable=False,
        server_default=sa.false()))
    op.add_column("projects", sa.Column(
        "budget_alert_100_sent", sa.Boolean(), nullable=False,
        server_default=sa.false()))


def downgrade():
    op.drop_column("projects", "budget_alert_100_sent")
    op.drop_column("projects", "budget_alert_80_sent")
    op.drop_column("projects", "webhook_url")
