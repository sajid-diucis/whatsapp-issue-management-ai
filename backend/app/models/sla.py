"""M4: SLA policies, per-issue SLA tracking, and resolution cycles.

Deterministic rule-based timing: policies are per-urgency and editable by
super admins; the follow-up worker reads them from here (never hardcodes
timing into worker logic). ``IssueSla`` stores only timestamps that are either
observed facts (first response, waiting start) or derived deadlines; the SLA
state itself is computed from those timestamps by ``app.services.sla`` so a
stale status field can never mislead the engine.
"""

import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SlaPolicy(Base):
    """Per-urgency SLA timing and reminder/escalation schedule."""

    __tablename__ = "sla_policies"
    __table_args__ = (UniqueConstraint("urgency", name="uq_sla_policies_urgency"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    urgency: Mapped[str] = mapped_column(String(20), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    # Response SLA: time allowed for a qualifying admin action (assign/IN_PROGRESS).
    response_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Resolution SLA: time allowed from creation to RESOLVED.
    resolution_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    first_reminder_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    first_escalation_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    repeat_escalation_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class IssueSla(Base):
    """Per-issue SLA clock: observed timestamps + derived deadlines."""

    __tablename__ = "issue_sla"
    __table_args__ = (
        UniqueConstraint("issue_id", name="uq_issue_sla_issue_id"),
        Index("ix_issue_sla_escalation_level", "escalation_level"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"), nullable=False)
    # Response clock
    first_response_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    response_deadline: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    # Resolution clock (first cycle; later cycles live on resolution_cycles)
    resolution_deadline: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    # Waiting state (Rule 5)
    waiting_started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    waiting_reason: Mapped[str | None] = mapped_column(String(255))
    waiting_note: Mapped[str | None] = mapped_column(Text)
    waiting_admin_id: Mapped[int | None] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    waiting_reminder_last_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    # Escalation state
    escalation_level: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    escalated_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_escalation_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_reminder_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    # Which resolution cycle is current (0 = first)
    resolution_cycle: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ResolutionCycle(Base):
    """Each resolution attempt for an issue (supports multiple cycles)."""

    __tablename__ = "resolution_cycles"
    __table_args__ = (
        UniqueConstraint("issue_id", "cycle_number", name="uq_resolution_cycles_issue_cycle"),
        Index("ix_resolution_cycles_issue_id", "issue_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"), nullable=False)
    cycle_number: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    reopened_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_duration_seconds: Mapped[int | None] = mapped_column(Integer)
    resolution_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
