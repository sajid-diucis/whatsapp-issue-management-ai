"""M5: reporter identity, conversation contexts, communication timeline, evidence

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29

Adds:
- reporters              (WhatsApp identity, keyed by JID)
- conversation_contexts  (CRH pending-question context)
- communication_messages (admin <-> reporter timeline)
- evidence               (media attachments / IEM)
- messages.sender_name, issue_reports.reporter_db_id
All existing rows are preserved; no destructive change.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "reporters",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("whatsapp_jid", sa.String(length=255), nullable=False),
        sa.Column("phone_normalized", sa.String(length=32), nullable=True),
        sa.Column("profile_name", sa.String(length=200), nullable=True),
        sa.Column("raw_jid", sa.String(length=255), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("report_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("whatsapp_jid", name="uq_reporters_whatsapp_jid"),
    )
    op.create_index("ix_reporters_phone_normalized", "reporters", ["phone_normalized"])

    op.create_table(
        "communication_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey("issues.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reporter_id", sa.Integer(), sa.ForeignKey("reporters.id", ondelete="SET NULL"), nullable=True),
        sa.Column("direction", sa.String(length=12), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("channel_id", sa.String(length=255), nullable=True),
        sa.Column("channel_type", sa.String(length=20), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False, server_default=sa.text("'waha'")),
        sa.Column("provider_message_id", sa.String(length=255), nullable=True),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("outbound_id", sa.Integer(), sa.ForeignKey("outbound_messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("admin_id", sa.Integer(), sa.ForeignKey("admins.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'delivered'")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_communication_messages_issue_id", "communication_messages", ["issue_id"])
    op.create_index("ix_communication_messages_reporter_id", "communication_messages", ["reporter_id"])
    op.create_index("ix_communication_messages_created_at", "communication_messages", ["created_at"])

    op.create_table(
        "conversation_contexts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("conversation_id", sa.String(length=64), nullable=False),
        sa.Column("reporter_id", sa.Integer(), sa.ForeignKey("reporters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey("issues.id", ondelete="SET NULL"), nullable=True),
        sa.Column("state", sa.String(length=30), nullable=False, server_default=sa.text("'WAITING_FOR_REPORTER'")),
        sa.Column("pending_question", sa.Text(), nullable=True),
        sa.Column("missing_information", sa.String(length=200), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("origin", sa.String(length=40), nullable=False, server_default=sa.text("'auto_followup'")),
        sa.Column("last_outgoing_message_id", sa.Integer(), sa.ForeignKey("communication_messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("last_incoming_message_id", sa.Integer(), sa.ForeignKey("communication_messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("conversation_id", name="uq_conversation_contexts_conversation_id"),
    )
    op.create_index("ix_conversation_contexts_reporter_state", "conversation_contexts", ["reporter_id", "state"])
    op.create_index("ix_conversation_contexts_issue_id", "conversation_contexts", ["issue_id"])

    op.create_table(
        "evidence",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey("issues.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reporter_id", sa.Integer(), sa.ForeignKey("reporters.id", ondelete="SET NULL"), nullable=True),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_message_id", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=True),
        sa.Column("mime_type", sa.String(length=120), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=True),
        sa.Column("storage_ref", sa.String(length=500), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("provider", "provider_message_id", name="uq_evidence_provider_message_id"),
    )
    op.create_index("ix_evidence_issue_id", "evidence", ["issue_id"])
    op.create_index("ix_evidence_reporter_id", "evidence", ["reporter_id"])

    op.add_column("messages", sa.Column("sender_name", sa.String(length=200), nullable=True))
    op.add_column("issue_reports", sa.Column("reporter_db_id", sa.Integer(), nullable=True))
    op.create_index("ix_issue_reports_reporter_db_id", "issue_reports", ["reporter_db_id"])


def downgrade() -> None:
    op.drop_index("ix_issue_reports_reporter_db_id", table_name="issue_reports")
    op.drop_column("issue_reports", "reporter_db_id")
    op.drop_column("messages", "sender_name")
    op.drop_index("ix_evidence_reporter_id", table_name="evidence")
    op.drop_index("ix_evidence_issue_id", table_name="evidence")
    op.drop_table("evidence")
    op.drop_index("ix_conversation_contexts_issue_id", table_name="conversation_contexts")
    op.drop_index("ix_conversation_contexts_reporter_state", table_name="conversation_contexts")
    op.drop_table("conversation_contexts")
    op.drop_index("ix_communication_messages_created_at", table_name="communication_messages")
    op.drop_index("ix_communication_messages_reporter_id", table_name="communication_messages")
    op.drop_index("ix_communication_messages_issue_id", table_name="communication_messages")
    op.drop_table("communication_messages")
    op.drop_index("ix_reporters_phone_normalized", table_name="reporters")
    op.drop_table("reporters")
