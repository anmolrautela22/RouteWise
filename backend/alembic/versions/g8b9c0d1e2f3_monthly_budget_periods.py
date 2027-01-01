"""Monthly budget periods on projects.

budget_period is "none" (lifetime budget, the old behaviour) or
"monthly" (budget applies to the current UTC calendar month).
budget_alert_period records which month ("YYYY-MM") the alert flags
belong to, so they can re-arm when the month rolls over.

Revision ID: g8b9c0d1e2f3
Revises: f7a8b9c0d1e2
"""
from alembic import op
import sqlalchemy as sa

revision = "g8b9c0d1e2f3"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("projects", sa.Column(
        "budget_period", sa.String(20), nullable=False,
        server_default="none"))
    op.add_column("projects", sa.Column(
        "budget_alert_period", sa.String(7), nullable=True))


def downgrade():
    op.drop_column("projects", "budget_alert_period")
    op.drop_column("projects", "budget_period")
