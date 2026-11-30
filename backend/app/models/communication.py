"""Admin <-> reporter communication timeline (M5).

One row per message shown in the dashboard communication timeline: inbound
group/private reports, automated follow-up questions, admin-initiated DMs,
and reporter replies. Rows reference the durable ``messages`` (inbound) or
``outbound_messages`` (outbound) records so delivery state stays on the
outbox; this table only adds the conversational context (issue + reporter +
direction + kind) needed to render a coherent timeline without scanning every
provider event.
"""

import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import CommunicationDirection, CommunicationKind


class CommunicationMessage(Base):
    __tablename__ = "communication_messages"
    __table_args__ = (
        Index("ix_communication_messages_issue_id", "issue_id"),
        Index("ix_communication_messages_reporter_id", "reporter_id"),
        Index("ix_communication_messages_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="SET NULL"))
    reporter_id: Mapped[int | None] = mapped_column(ForeignKey("reporters.id", ondelete="SET NULL"))
    # inbound (reporter -> system) | outbound (system -> reporter).
    direction: Mapped[str] = mapped_column(
        Enum(CommunicationDirection, native_enum=False, length=12, create_constraint=False),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(
        Enum(CommunicationKind, native_enum=False, length=24, create_constraint=False),
        nullable=False,
    )
    text: Mapped[str | None] = mapped_column(Text)
    channel_id: Mapped[str | None] = mapped_column(String(255))
    channel_type: Mapped[str | None] = mapped_column(String(20))
    provider: Mapped[str] = mapped_column(String(50), default="waha", server_default="waha", nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    # Durable source rows when this communication maps to one.
    message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id", ondelete="SET NULL"))
    outbound_id: Mapped[int | None] = mapped_column(ForeignKey("outbound_messages.id", ondelete="SET NULL"))
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="delivered", server_default="delivered", nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
