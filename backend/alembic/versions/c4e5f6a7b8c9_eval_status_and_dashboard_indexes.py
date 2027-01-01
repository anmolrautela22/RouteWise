"""Eval run status/category columns and dashboard composite indexes.

Revision ID: c4e5f6a7b8c9
Revises: b840faa2e532
"""
from alembic import op
import sqlalchemy as sa

revision = "c4e5f6a7b8c9"
down_revision = "b840faa2e532"
branch_labels = None
depends_on = None


def upgrade():
    # Eval lifecycle: runs are queued, claimed by the worker (or run inline
    # in mock/local mode), then completed or failed.
    op.add_column("eval_runs", sa.Column(
        "status", sa.String(20), nullable=False, server_default="queued"))
    op.add_column("eval_runs", sa.Column(
        "prompt_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("eval_runs", sa.Column(
        "passed_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("eval_runs", sa.Column("error", sa.Text(), nullable=True))
    op.add_column("eval_runs", sa.Column(
        "completed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_eval_runs_status", "eval_runs", ["status"])
    op.create_index("ix_eval_runs_created_at", "eval_runs", ["created_at"])

    op.add_column("eval_results", sa.Column(
        "prompt_id", sa.String(40), nullable=False, server_default=""))
    op.add_column("eval_results", sa.Column(
        "category", sa.String(40), nullable=False, server_default=""))
    op.add_column("eval_results", sa.Column(
        "difficulty", sa.String(20), nullable=False, server_default=""))
    op.add_column("eval_results", sa.Column(
        "tier", sa.String(20), nullable=False, server_default=""))
    op.add_column("eval_results", sa.Column(
        "estimated_cost_usd", sa.Float(), nullable=False, server_default="0"))
    op.create_index("ix_eval_results_category", "eval_results", ["category"])

    # Composite indexes matching the dashboard aggregate and explorer
    # queries (per-project spend over time, status filter, model mix,
    # newest-first pagination).
    op.create_index("ix_requests_project_created", "requests",
                    ["project_id", "created_at"])
    op.create_index("ix_requests_status_created", "requests",
                    ["status", "created_at"])
    op.create_index("ix_requests_model_created", "requests",
                    ["model_id", "created_at"])
    op.create_index("ix_requests_created_id", "requests",
                    ["created_at", "id"])
    op.create_index("ix_requests_status_latency", "requests",
                    ["status", "latency_ms"])


def downgrade():
    op.drop_index("ix_requests_status_latency", table_name="requests")
    op.drop_index("ix_requests_created_id", table_name="requests")
    op.drop_index("ix_requests_model_created", table_name="requests")
    op.drop_index("ix_requests_status_created", table_name="requests")
    op.drop_index("ix_requests_project_created", table_name="requests")
    op.drop_index("ix_eval_results_category", table_name="eval_results")
    op.drop_column("eval_results", "estimated_cost_usd")
    op.drop_column("eval_results", "tier")
    op.drop_column("eval_results", "difficulty")
    op.drop_column("eval_results", "category")
    op.drop_column("eval_results", "prompt_id")
    op.drop_index("ix_eval_runs_created_at", table_name="eval_runs")
    op.drop_index("ix_eval_runs_status", table_name="eval_runs")
    op.drop_column("eval_runs", "completed_at")
    op.drop_column("eval_runs", "error")
    op.drop_column("eval_runs", "passed_count")
    op.drop_column("eval_runs", "prompt_count")
    op.drop_column("eval_runs", "status")
