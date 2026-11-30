"""M4: follow-up / escalation event log and dashboard notification center.

``FollowupEvent`` is the idempotency-protected audit trail for every scheduled
SLA action (reminder, breach, escalation, waiting follow-up). The unique
``idempotency_key`` prevents duplicate events when the worker runs multiple
times or concurrently; delivery state is tracked separately on the event. Only
safe, admin-facing error text is stored (never credentials or full payloads).

``AdminNotification`` is the in-dashboard notification center row; it points at
its originating follow-up event so "delivered" can never be confused with
"queued".
"""

import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FollowupEvent(Base):
    """One scheduled follow-up/reminder/escalation action for an issue."""

    __tablename__ = "followup_events"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_followup_events_idempotency_key"),
        Index("ix_followup_events_issue_id", "issue_id"),
        Index("ix_followup_events_status", "status"),
        Index("ix_followup_events_scheduled_at", "scheduled_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"), nullable=False)
    # stable origin, e.g. "response_reminder", "resolution_escalation"
    rule_id: Mapped[str] = mapped_column(String(60), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    sla_type: Mapped[str | None] = mapped_column(String(20))  # response | resolution | assignment | waiting
    level: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="scheduled", server_default="scheduled", nullable=False)
    # Priorities in SLA state (ON_TRACK etc.) and scheduling
    due_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    executed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    recipient_type: Mapped[str | None] = mapped_column(String(20))  # assigned_admin | super_admin | escalation_recipient | admin_group | unconfigured
    recipient: Mapped[str | None] = mapped_column(String(254))
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    channel: Mapped[str] = mapped_column(String(20), default="dashboard", server_default="dashboard", nullable=False)
    delivery_status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued", nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    error_info: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class AdminNotification(Base):
    """In-dashboard notification for an administrator."""

    __tablename__ = "admin_notifications"
    __table_args__ = (
        UniqueConstraint("followup_event_id", "admin_id", name="uq_admin_notifications_event_admin"),
        Index("ix_admin_notifications_admin_id", "admin_id"),
        Index("ix_admin_notifications_read", "admin_id", "read_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.id", ondelete="CASCADE"), nullable=False)
    followup_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("followup_events.id", ondelete="CASCADE")
    )
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40), nullable=False)  # reminder | breach | escalation | waiting | reopened | unconfigured
    title: Mapped[str | None] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(Text)
    level: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    read_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
