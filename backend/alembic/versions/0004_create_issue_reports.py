"""create issue_reports (link multiple reports to one issue)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "issue_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "issue_id",
            sa.Integer(),
            sa.ForeignKey("issues.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "message_id",
            sa.Integer(),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("reporter_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("message_id", name="uq_issue_reports_message_id"),
    )
    op.create_index("ix_issue_reports_issue_id", "issue_reports", ["issue_id"])

    # Backfill: every existing issue's originating report becomes its first
    # report row, so historical reports are preserved and tracked.
    op.execute(
        sa.text(
            """
            INSERT INTO issue_reports (issue_id, message_id, reporter_id)
            SELECT i.id, i.source_message_id, m.sender_id
            FROM issues i
            JOIN messages m ON m.id = i.source_message_id
            WHERE i.source_message_id IS NOT NULL
            """
        )
    )


def downgrade() -> None:
    op.drop_table("issue_reports")
