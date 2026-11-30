"""Enum values shared by ORM models."""

import enum


class MessageStatus(str, enum.Enum):
    queued = "queued"
    processing = "processing"
    processed = "processed"
    failed = "failed"


class JobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


class IssueStatus(str, enum.Enum):
    """Administrative lifecycle of an issue record (changed by admins only)."""

    new = "new"
    assigned = "assigned"
    in_progress = "in_progress"
    waiting = "waiting"
    resolved = "resolved"
    closed = "closed"


class OutboundKind(str, enum.Enum):
    """Purpose of an outbound notification message."""

    ack = "ack"
    resolution = "resolution"
    admin_dm = "admin_dm"
    followup = "followup"


class OutboundStatus(str, enum.Enum):
    """Delivery state of an outbound notification."""

    pending = "pending"
    sent = "sent"
    failed = "failed"


class CommunicationDirection(str, enum.Enum):
    """Direction of a communication timeline row (M5)."""

    inbound = "inbound"
    outbound = "outbound"


class CommunicationKind(str, enum.Enum):
    """Kind of a communication timeline row (M5)."""

    report = "report"                     # inbound group/private report
    reply = "reply"                       # inbound private reply to a question
    acknowledgement = "acknowledgement"   # outbound system acknowledgement
    resolution = "resolution"             # outbound resolution notification
    followup = "followup"                 # outbound automated follow-up question
    admin_dm = "admin_dm"                 # outbound admin-initiated message
    note = "note"                         # informational system row