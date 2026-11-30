"""create messages and background_jobs

Revision ID: 0001
Revises:
Create Date: 2026-11-28

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_message_id", sa.String(length=255), nullable=False),
        sa.Column("provider_account_id", sa.String(length=255), nullable=True),
        sa.Column("sender_id", sa.String(length=64), nullable=True),
        sa.Column("channel_id", sa.String(length=255), nullable=True),
        sa.Column("channel_type", sa.String(length=20), nullable=True),
        sa.Column("message_type", sa.String(length=30), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("provider_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("raw_payload", sa.JSON(), nullable=False),
        sa.Column(
            "processing_status",
            sa.Enum(
                "queued",
                "processing",
                "processed",
                "failed",
                name="messagestatus",
                native_enum=False,
                length=20,
                create_constraint=False,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("error_info", sa.Text(), nullable=True),
        sa.UniqueConstraint("provider", "provider_message_id", name="uq_messages_provider_message_id"),
    )
    op.create_index("ix_messages_processing_status", "messages", ["processing_status"])

    op.create_table(
        "background_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_type", sa.String(length=50), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "done",
                "failed",
                name="jobstatus",
                native_enum=False,
                length=20,
                create_constraint=False,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_background_jobs_status_available_at", "background_jobs", ["status", "available_at"])


def downgrade() -> None:
    op.drop_index("ix_background_jobs_status_available_at", table_name="background_jobs")
    op.drop_table("background_jobs")
    op.drop_index("ix_messages_processing_status", table_name="messages")
    op.drop_table("messages")