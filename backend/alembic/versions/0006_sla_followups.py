"""M4: SLA policies, per-issue SLA tracking, follow-up events, resolution cycles, admin notifications

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_POLICIES = [
    # urgency, response, resolution, first_reminder, first_escalation, repeat_escalation
    ("critical", 15, 240, 15, 30, 30),
    ("high", 60, 480, 60, 120, 120),
    ("medium", 360, 2880, 360, 720, 720),
    ("low", 1440, 10080, 1440, 2880, 1440),
    ("unknown", 360, 2880, 360, 720, 720),
]


def upgrade() -> None:
    op.create_table(
        "sla_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("urgency", sa.String(length=20), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("response_minutes", sa.Integer(), nullable=False),
        sa.Column("resolution_minutes", sa.Integer(), nullable=False),
        sa.Column("first_reminder_minutes", sa.Integer(), nullable=False),
        sa.Column("first_escalation_minutes", sa.Integer(), nullable=False),
        sa.Column("repeat_escalation_minutes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("urgency", name="uq_sla_policies_urgency"),
    )

    op.create_table(
        "issue_sla",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey("issues.id", ondelete="CASCADE"), nullable=False),
        sa.Column("first_response_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("response_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("waiting_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("waiting_reason", sa.String(length=255), nullable=True),
        sa.Column("waiting_note", sa.Text(), nullable=True),
        sa.Column("waiting_admin_id", sa.Integer(), sa.ForeignKey("admins.id", ondelete="SET NULL"), nullable=True),
        sa.Column("waiting_reminder_last_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalation_level", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_escalation_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_reminder_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_cycle", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("issue_id", name="uq_issue_sla_issue_id"),
    )
    op.create_index("ix_issue_sla_escalation_level", "issue_sla", ["escalation_level"])

    op.create_table(
        "resolution_cycles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey("issues.id", ondelete="CASCADE"), nullable=False),
        sa.Column("cycle_number", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reopened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_duration_seconds", sa.Integer(), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("issue_id", "cycle_number", name="uq_resolution_cycles_issue_cycle"),
    )
    op.create_index("ix_resolution_cycles_issue_id", "resolution_cycles", ["issue_id"])

    op.create_table(
        "followup_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey("issues.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_id", sa.String(length=60), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("sla_type", sa.String(length=20), nullable=True),
        sa.Column("level", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'scheduled'")),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recipient_type", sa.String(length=20), nullable=True),
        sa.Column("recipient", sa.String(length=254), nullable=True),
        sa.Column("admin_id", sa.Integer(), sa.ForeignKey("admins.id", ondelete="SET NULL"), nullable=True),
        sa.Column("channel", sa.String(length=20), nullable=False, server_default=sa.text("'dashboard'")),
        sa.Column("delivery_status", sa.String(length=20), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error_info", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_followup_events_idempotency_key"),
    )
    op.create_index("ix_followup_events_issue_id", "followup_events", ["issue_id"])
    op.create_index("ix_followup_events_status", "followup_events", ["status"])
    op.create_index("ix_followup_events_scheduled_at", "followup_events", ["scheduled_at"])

    op.create_table(
        "admin_notifications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("admin_id", sa.Integer(), sa.ForeignKey("admins.id", ondelete="CASCADE"), nullable=False),
        sa.Column("followup_event_id", sa.Integer(), sa.ForeignKey("followup_events.id", ondelete="CASCADE"), nullable=True),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey("issues.id", ondelete="CASCADE"), nullable=True),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("level", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("followup_event_id", "admin_id", name="uq_admin_notifications_event_admin"),
    )
    op.create_index("ix_admin_notifications_admin_id", "admin_notifications", ["admin_id"])
    op.create_index("ix_admin_notifications_read", "admin_notifications", ["admin_id", "read_at"])

    # Seed default SLA policies (overridable by super admins later).
    for urgency, resp, reso, remind, esc, repeat in DEFAULT_POLICIES:
        op.execute(
            sa.text(
                "INSERT INTO sla_policies (urgency, response_minutes, resolution_minutes, "
                "first_reminder_minutes, first_escalation_minutes, repeat_escalation_minutes) "
                "VALUES (:u, :r, :s, :m, :e, :p)"
            ).bindparams(
                u=urgency, r=resp, s=reso, m=remind, e=esc, p=repeat
            )
        )


def downgrade() -> None:
    op.drop_table("admin_notifications")
    op.drop_table("followup_events")
    op.drop_table("resolution_cycles")
    op.drop_index("ix_issue_sla_escalation_level", table_name="issue_sla")
    op.drop_table("issue_sla")
    op.drop_table("sla_policies")
