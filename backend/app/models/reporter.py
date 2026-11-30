"""Reporter identity: a WhatsApp user who has reported into the system.

Identity is keyed by the WhatsApp JID (``whatsapp_jid``), never by the
display name (push names change and are frequently missing). Phone numbers
are normalized when possible and kept alongside the raw identifier for
auditing. One reporter can submit many reports across many groups.
"""

import datetime

from sqlalchemy import DateTime, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Reporter(Base):
    __tablename__ = "reporters"
    __table_args__ = (
        UniqueConstraint("whatsapp_jid", name="uq_reporters_whatsapp_jid"),
        Index("ix_reporters_phone_normalized", "phone_normalized"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Canonical WhatsApp identifier, e.g. "8801XXXXXXXXX@c.us". Primary key of
    # the reporter record; display names are never used for identity.
    whatsapp_jid: Mapped[str] = mapped_column(String(255), nullable=False)
    # Optional normalized phone (digits only, without @c.us/@g.us suffix).
    phone_normalized: Mapped[str | None] = mapped_column(String(32))
    # LID -> real phone resolution (WAHA contacts API): when WhatsApp hands us
    # a temporary @lid id, WAHA can often resolve the real @c.us JID/phone.
    # Kept separate from whatsapp_jid/phone_normalized so the original identity
    # is preserved for auditing while the dashboard can show a real number and
    # admin DMs can target the resolved @c.us JID.
    resolved_jid: Mapped[str | None] = mapped_column(String(255))
    resolved_phone: Mapped[str | None] = mapped_column(String(32))
    resolved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    resolve_error: Mapped[str | None] = mapped_column(String(255))
    profile_name: Mapped[str | None] = mapped_column(String(200))
    # The raw JID as first observed (e.g. a @lid temporary id) for auditing.
    raw_jid: Mapped[str | None] = mapped_column(String(255))
    first_seen_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    report_count: Mapped[int] = mapped_column(default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
