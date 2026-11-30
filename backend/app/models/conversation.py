"""Persistent conversation context for context-aware reply handling (CRH).

When the system (or an admin) asks a reporter a follow-up question, a context
row records the pending conversation: which issue it belongs to, what was
asked, what is still missing, and when it expires. Incoming private replies
are matched against the reporter's active contexts so a DM can be attached to
the correct issue instead of being misread as a brand-new report.
"""

import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ConversationContext(Base):
    __tablename__ = "conversation_contexts"
    __table_args__ = (
        UniqueConstraint("conversation_id", name="uq_conversation_contexts_conversation_id"),
        Index("ix_conversation_contexts_reporter_state", "reporter_id", "state"),
        Index("ix_conversation_contexts_issue_id", "issue_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reporter_id: Mapped[int] = mapped_column(
        ForeignKey("reporters.id", ondelete="CASCADE"), nullable=False
    )
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="SET NULL"))
    # OPEN | WAITING_FOR_REPORTER | WAITING_FOR_ADMIN | COMPLETED | EXPIRED
    state: Mapped[str] = mapped_column(String(30), default="WAITING_FOR_REPORTER", server_default="WAITING_FOR_REPORTER", nullable=False)
    pending_question: Mapped[str | None] = mapped_column(Text)
    # Short human description of what information is still missing (e.g. "location").
    missing_information: Mapped[str | None] = mapped_column(String(200))
    detail: Mapped[dict | None] = mapped_column(JSON)
    # Idempotency: one context per (reporter, outgoing follow-up conversation).
    origin: Mapped[str] = mapped_column(String(40), default="auto_followup", server_default="auto_followup", nullable=False)
    last_outgoing_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("communication_messages.id", ondelete="SET NULL")
    )
    last_incoming_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("communication_messages.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
