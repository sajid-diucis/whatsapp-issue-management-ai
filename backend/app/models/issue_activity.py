"""Append-only activity timeline for an issue (dashboard display).

Every notable event - creation, linked report, assignment, status change,
resolution, reopening, internal comment - appends a row. ``IssueStatusEvent``
remains the source of truth for status transitions; this table denormalizes a
human-readable feed plus event metadata for the dashboard timeline.
"""

import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class IssueActivity(Base):
    __tablename__ = "issue_activity"
    __table_args__ = (
        Index("ix_issue_activity_issue_id", "issue_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(
        ForeignKey("issues.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(20), default="system", server_default="system", nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    actor_name: Mapped[str | None] = mapped_column(String(200))
    message: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )