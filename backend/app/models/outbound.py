"""Outbox for outbound WhatsApp notifications (acknowledgements + resolutions).

One row per notification to send; delivery is performed by the ``send_outbound``
background job. Duplicates are prevented with partial unique indexes:
- at most one ``ack`` per source message (``kind, message_id``)
- at most one ``resolution`` per issue (``kind, issue_id``)
``postgresql_where`` scopes the indexes on PostgreSQL; on other dialects
(SQLite tests) NULLs are still treated as distinct, which keeps the same
semantics because ``message_id`` is always set for acks and ``issue_id`` is
always set for resolutions.
"""

import datetime

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import OutboundKind, OutboundStatus


class OutboundMessage(Base):
    __tablename__ = "outbound_messages"
    __table_args__ = (
        Index(
            "uq_outbound_ack_message",
            "kind",
            "message_id",
            unique=True,
            postgresql_where=text("kind = 'ack'"),
        ),
        Index(
            "uq_outbound_resolution_issue",
            "kind",
            "issue_id",
            unique=True,
            postgresql_where=text("kind = 'resolution'"),
        ),
        Index("ix_outbound_messages_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(
        Enum(OutboundKind, native_enum=False, length=20, create_constraint=False),
        nullable=False,
    )
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    language: Mapped[str | None] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text, nullable=False)
    reply_to: Mapped[str | None] = mapped_column(String(255))
    channel_id: Mapped[str] = mapped_column(String(255), nullable=False)
    channel_type: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(
        Enum(OutboundStatus, native_enum=False, length=20, create_constraint=False),
        default=OutboundStatus.pending,
        server_default="pending",
        nullable=False,
    )
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    error_info: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )