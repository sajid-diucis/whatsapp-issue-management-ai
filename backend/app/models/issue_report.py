"""Links one inbound report message to the issue it belongs to.

Every report (the original and later duplicate or follow-up reports) gets
a row, so one issue can accumulate many reporters while the original
``messages`` rows are always preserved. ``message_id`` is unique: replaying
the same WhatsApp message can never create a second link.
"""

import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class IssueReport(Base):
    """One report message linked to one issue."""

    __tablename__ = "issue_reports"
    __table_args__ = (
        UniqueConstraint("message_id", name="uq_issue_reports_message_id"),
        Index("ix_issue_reports_issue_id", "issue_id"),
        Index("ix_issue_reports_reporter_db_id", "reporter_db_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(
        ForeignKey("issues.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    reporter_id: Mapped[str | None] = mapped_column(String(64))
    # M5: stable Reporter identity (nullable for rows created before M5).
    reporter_db_id: Mapped[int | None] = mapped_column(
        ForeignKey("reporters.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
