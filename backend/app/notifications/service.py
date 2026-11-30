"""Outbound notification outbox: decide, enqueue, and send.

The pipeline never sends inside a webhook request. Genuine extractions enqueue
an acknowledgement (outbound row + ``send_outbound`` job) inside the worker;
authorized admin resolutions enqueue a resolution notification. Deduplication
is enforced by partial unique indexes on ``outbound_messages`` plus an explicit
pre-check, so retries and repeated calls cannot produce duplicates.
"""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.schemas import Intent
from app.dedup.rules import DEDUP_INTENTS
from app.models import (
    BackgroundJob,
    Issue,
    IssueReport,
    IssueStatus,
    IssueStatusEvent,
    JobStatus,
    Message,
    MessageExtraction,
    OutboundKind,
    OutboundMessage,
    OutboundStatus,
)
from app.notifications.templates import acknowledgement_text, resolution_text

logger = logging.getLogger(__name__)

JOB_TYPE_SEND_OUTBOUND = "send_outbound"

ACK_INTENTS = {
    Intent.new_issue.value,
    Intent.additional_information.value,
    Intent.unresolved.value,
}


def should_acknowledge(extraction, settings) -> bool:
    """Return True when a successful extraction warrants an acknowledgement.

    Only genuine, confident issue-related reports are acknowledged. Ordinary
    conversation, unclear reports, a fresh ``reported_resolved`` status report,
    and low-confidence results are not acknowledged.
    """
    if not extraction.is_issue:
        return False
    if extraction.intent not in ACK_INTENTS:
        return False
    if extraction.confidence is None or extraction.confidence < settings.ack_confidence_threshold:
        return False
    return True


async def create_issue_from_extraction(
    session: AsyncSession, *, message: Message, extraction: MessageExtraction
) -> Issue | None:
    """Create a persistent issue record for a genuine ``new_issue`` report.

    Returns None for any other intent; duplicate detection and the grouping of
    follow-up reports into the same issue arrive in a later milestone, so each
    new-issue report currently starts its own record.
    """
    if not extraction.is_issue or extraction.intent != Intent.new_issue.value:
        return None
    issue = Issue(
        ref_id="",
        title=extraction.issue_title,
        description=extraction.problem_description,
        category=extraction.category,
        location=extraction.location,
        urgency=extraction.urgency,
        status=IssueStatus.new.value,
        source_message_id=message.id,
    )
    session.add(issue)
    await session.flush()
    issue.ref_id = f"ISS-{issue.id:04d}"
    session.add(
        IssueStatusEvent(
            issue_id=issue.id,
            from_status=None,
            to_status=IssueStatus.new.value,
            actor="system",
            note="created from first report",
        )
    )
    await _link_report(session, issue=issue, message=message)
    return issue


async def _has_kind_for(session: AsyncSession, kind: str, *, message_id: int | None, issue_id: int | None) -> bool:
    stmt = select(OutboundMessage.id).where(OutboundMessage.kind == kind)
    if message_id is not None:
        stmt = stmt.where(OutboundMessage.message_id == message_id)
    if issue_id is not None:
        stmt = stmt.where(OutboundMessage.issue_id == issue_id)
    return await session.scalar(stmt) is not None


async def enqueue_acknowledgement(
    session: AsyncSession, *, message: Message, extraction: MessageExtraction, settings
) -> OutboundMessage | None:
    """Queue an acknowledgement for a processed message, idempotently."""
    if await _has_kind_for(session, OutboundKind.ack.value, message_id=message.id, issue_id=None):
        return None
    issue = await session.scalar(
        select(Issue)
        .join(IssueReport, IssueReport.issue_id == Issue.id)
        .where(IssueReport.message_id == message.id)
    )
    outbound = OutboundMessage(
        kind=OutboundKind.ack.value,
        message_id=message.id,
        provider=message.provider or "waha",
        language=extraction.language,
        text=acknowledgement_text(extraction.language, issue.ref_id if issue else None),
        reply_to=message.provider_message_id,
        channel_id=message.channel_id,
        channel_type=message.channel_type,
        status=OutboundStatus.pending.value,
    )
    session.add(outbound)
    await session.flush()
    session.add(
        BackgroundJob(
            job_type=JOB_TYPE_SEND_OUTBOUND,
            payload={"outbound_id": outbound.id},
            status=JobStatus.queued.value,
            attempts=0,
            max_attempts=settings.job_max_attempts,
        )
    )
    return outbound


async def enqueue_resolution_notification(
    session: AsyncSession, *, issue: Issue, settings
) -> OutboundMessage | None:
    """Queue a resolution notification for an issue's original reporting channel.

    Resolutions are sent to the channel the first report came from (group or
    private chat); the message is not quoted. Idempotent per issue.
    """
    source = None
    if issue.source_message_id is not None:
        source = await session.get(Message, issue.source_message_id)
    if source is None or not source.channel_id:
        logger.warning("Issue %s has no source channel; resolution notification skipped", issue.ref_id)
        return None

    if await _has_kind_for(session, OutboundKind.resolution.value, message_id=None, issue_id=issue.id):
        return None

    language = None
    extraction = await session.scalar(
        select(MessageExtraction).where(MessageExtraction.message_id == source.id)
    )
    if extraction is not None:
        language = extraction.language

    outbound = OutboundMessage(
        kind=OutboundKind.resolution.value,
        issue_id=issue.id,
        provider=source.provider or "waha",
        language=language,
        text=resolution_text(language, issue.ref_id),
        reply_to=None,
        channel_id=source.channel_id,
        channel_type=source.channel_type,
        status=OutboundStatus.pending.value,
    )
    session.add(outbound)
    await session.flush()
    session.add(
        BackgroundJob(
            job_type=JOB_TYPE_SEND_OUTBOUND,
            payload={"outbound_id": outbound.id},
            status=JobStatus.queued.value,
            attempts=0,
            max_attempts=settings.job_max_attempts,
        )
    )
    return outbound

async def _link_report(session: AsyncSession, *, issue: Issue, message: Message) -> None:
    """Track one report message under an issue (idempotent per message).

    A message is only ever linked once - replaying the same WhatsApp
    message cannot create a second link, so duplicate job processing stays
    safe.
    """
    existing = await session.scalar(
        select(IssueReport.id).where(IssueReport.message_id == message.id)
    )
    if existing is not None:
        return
    session.add(
        IssueReport(
            issue_id=issue.id,
            message_id=message.id,
            reporter_id=message.sender_id,
        )
    )


async def resolve_issue_link(
    session: AsyncSession,
    *,
    message: Message,
    extraction: MessageExtraction,
    duplicate_issue: Issue | None = None,
    settings=None,
) -> Issue | None:
    """Return the issue a report belongs to, linking or creating it.

    - A confident duplicate (computed before this call) links the report to
      the existing issue: no new Issue ID, original record preserved, and
      the new reporter/message tracked as an additional report.
    - A genuine ``new_issue`` without a duplicate creates a fresh issue.
    - Follow-up intents (``additional_information`` / ``unresolved``) without
      a match stay unlinked, preserving their existing behaviour.

    M4: every linked/created issue gets its SLA clock initialized here so the
    follow-up worker can evaluate it. Returns None when no issue is involved.
    """
    if not extraction.is_issue or extraction.intent not in DEDUP_INTENTS:
        return None
    issue = None
    if duplicate_issue is not None:
        await _link_report(session, issue=duplicate_issue, message=message)
        issue = duplicate_issue
    elif extraction.intent == Intent.new_issue.value:
        issue = await create_issue_from_extraction(session, message=message, extraction=extraction)
    if issue is not None and settings is not None:
        from app.services import followups

        await followups.ensure_issue_sla(session, issue=issue, settings=settings)
    return issue
