"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "titles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("netflix_id", sa.String(32), nullable=True),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("type", sa.String(10), nullable=False),
        sa.Column("first_seen", sa.Date(), nullable=True),
        sa.Column("last_seen", sa.Date(), nullable=True),
        sa.UniqueConstraint("netflix_id", name="uq_titles_netflix_id"),
        sa.CheckConstraint("type IN ('show','movie','unknown')", name="ck_titles_type"),
    )
    op.create_index("ix_titles_name", "titles", ["name"])

    op.create_table(
        "charts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("list_type", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("date", "list_type", name="uq_charts_date_list_type"),
        sa.CheckConstraint(
            "list_type IN ('shows','movies','combined')", name="ck_charts_list_type"
        ),
    )
    op.create_index("ix_charts_date", "charts", ["date"])

    op.create_table(
        "chart_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "chart_id",
            sa.Integer(),
            sa.ForeignKey("charts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id"), nullable=False),
        sa.UniqueConstraint("chart_id", "rank", name="uq_chart_entries_chart_rank"),
        sa.CheckConstraint("rank BETWEEN 1 AND 10", name="ck_chart_entries_rank"),
    )
    op.create_index("ix_chart_entries_chart_id", "chart_entries", ["chart_id"])
    op.create_index("ix_chart_entries_title_id", "chart_entries", ["title_id"])

    op.create_table(
        "runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("debug_path", sa.String(500), nullable=True),
        sa.CheckConstraint("status IN ('running','success','failed')", name="ck_runs_status"),
    )
    op.create_index("ix_runs_status", "runs", ["status"])


def downgrade() -> None:
    op.drop_table("runs")
    op.drop_table("chart_entries")
    op.drop_table("charts")
    op.drop_table("titles")
