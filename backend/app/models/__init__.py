"""ORM model registry. Importing this module registers every model on Base.metadata."""

from app.models.enums import (
    CommunicationDirection,
    CommunicationKind,
    IssueStatus,
    JobStatus,
    MessageStatus,
    OutboundKind,
    OutboundStatus,
)
from app.models.admin import Admin
from app.models.communication import CommunicationMessage
from app.models.conversation import ConversationContext
from app.models.evidence import Evidence
from app.models.extraction import MessageExtraction
from app.models.followup import AdminNotification, FollowupEvent
from app.models.issue import Issue
from app.models.issue_activity import IssueActivity
from app.models.issue_comment import IssueComment
from app.models.issue_report import IssueReport
from app.models.issue_status_event import IssueStatusEvent
from app.models.job import BackgroundJob
from app.models.message import Message
from app.models.outbound import OutboundMessage
from app.models.reporter import Reporter
from app.models.session import AdminSession
from app.models.sla import IssueSla, ResolutionCycle, SlaPolicy

__all__ = [
    "Admin",
    "AdminNotification",
    "AdminSession",
    "BackgroundJob",
    "CommunicationDirection",
    "CommunicationKind",
    "CommunicationMessage",
    "ConversationContext",
    "Evidence",
    "FollowupEvent",
    "Issue",
    "IssueActivity",
    "IssueComment",
    "IssueReport",
    "IssueSla",
    "IssueStatus",
    "IssueStatusEvent",
    "JobStatus",
    "Message",
    "MessageExtraction",
    "MessageStatus",
    "OutboundKind",
    "OutboundMessage",
    "OutboundStatus",
    "Reporter",
    "ResolutionCycle",
    "SlaPolicy",
]
