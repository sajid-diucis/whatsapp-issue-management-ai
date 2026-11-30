"""Reporter communication: timeline rows, admin DMs, automated follow-ups (M5).

This service only *records and queues* outbound activity - actual delivery
happens through the existing ``send_outbound`` job + WAHA provider, so nothing
is ever sent inside a webhook request. Duplicate-send protection, cooldowns
and per-issue follow-up limits are enforced here, database-backed.
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    BackgroundJob,
    CommunicationDirection,
    CommunicationKind,
    CommunicationMessage,
    ConversationContext,
    Issue,
    IssueReport,
    JobStatus,
    Message,
    MessageExtraction,
    OutboundKind,
    OutboundMessage,
    OutboundStatus,
    Reporter,
)
from app.notifications.templates import followup_text
from app.services.reporters import normalize_jid

logger = logging.getLogger(__name__)

JOB_TYPE_SEND_OUTBOUND = "send_outbound"  # same outbox job the acks use


def reporter_private_jid(reporter: Reporter) -> str | None:
    """Best private WhatsApp destination for a reporter, or None.

    Prefers a WAHA-resolved real ``@c.us`` JID over a temporary ``@lid`` id;
    group JIDs are never valid DM destinations.
    """
    jid = normalize_jid(reporter.resolved_jid or reporter.whatsapp_jid)
    if jid and not jid.endswith("@g.us"):
        return jid
    return None


async def _comm_exists_for_message(session: AsyncSession, message_id: int) -> bool:
    return (
        await session.scalar(
            select(CommunicationMessage.id).where(
                CommunicationMessage.message_id == message_id
            )
        )
    ) is not None


async def record_inbound(
    session: AsyncSession,
    *,
    message: Message,
    issue_id: int | None,
    reporter: Reporter | None,
    kind: str = CommunicationKind.report.value,
) -> CommunicationMessage | None:
    """Add an inbound row to the issue's communication timeline (idempotent)."""
    if await _comm_exists_for_message(session, message.id):
        return None
    row = CommunicationMessage(
        issue_id=issue_id,
        reporter_id=reporter.id if reporter else None,
        direction=CommunicationDirection.inbound.value,
        kind=kind,
        text=message.text,
        channel_id=message.channel_id,
        channel_type=message.channel_type,
        provider=message.provider,
        provider_message_id=message.provider_message_id,
        message_id=message.id,
        status="delivered",
    )
    session.add(row)
    await session.flush()
    return row


async def issue_for_message(session: AsyncSession, message_id: int) -> Issue | None:
    """The issue a processed message belongs to (via its report link)."""
    report = await session.scalar(
        select(IssueReport).where(IssueReport.message_id == message_id)
    )
    if report is None:
        return None
    return await session.get(Issue, report.issue_id)


async def _enqueue_outbound(
    session: AsyncSession,
    *,
    kind: str,
    text: str,
    channel_id: str,
    channel_type: str,
    provider: str,
    language: str | None,
    issue_id: int | None,
    reporter_id: int | None,
    message_id: int | None,
    admin_id: int | None,
    reply_to: str | None,
    settings,
    comm_kind: str,
) -> OutboundMessage:
    """Create the outbox row, communication timeline row, and send job."""
    outbound = OutboundMessage(
        kind=kind,
        message_id=message_id,
        issue_id=issue_id,
        provider=provider,
        language=language,
        text=text,
        reply_to=reply_to,
        channel_id=channel_id,
        channel_type=channel_type,
        status=OutboundStatus.pending.value,
    )
    session.add(outbound)
    await session.flush()
    session.add(
        CommunicationMessage(
            issue_id=issue_id,
            reporter_id=reporter_id,
            direction=CommunicationDirection.outbound.value,
            kind=comm_kind,
            text=text,
            channel_id=channel_id,
            channel_type=channel_type,
            provider=provider,
            outbound_id=outbound.id,
            admin_id=admin_id,
            status=OutboundStatus.pending.value,
        )
    )
    session.add(
        BackgroundJob(
            job_type=JOB_TYPE_SEND_OUTBOUND,
            payload={"outbound_id": outbound.id},
            status=JobStatus.queued.value,
            attempts=0,
            max_attempts=settings.job_max_attempts,
        )
    )
    await session.flush()
    return outbound


async def enqueue_admin_dm(
    session: AsyncSession,
    *,
    issue: Issue,
    reporter: Reporter,
    admin,
    text: str,
    settings,
    channel_id: str | None = None,
) -> OutboundMessage | None:
    """Queue an admin-initiated personal message to a reporter.

    Idempotent: a pending/sent admin DM with the same text to the same
    reporter+issue is not sent twice. Returns None when suppressed.
    """
    destination = channel_id or reporter_private_jid(reporter)
    if not destination:
        logger.warning("Cannot DM reporter %s: no private destination", reporter.id)
        return None
    duplicate = await session.scalar(
        select(OutboundMessage.id)
        .where(
            OutboundMessage.kind == OutboundKind.admin_dm.value,
            OutboundMessage.issue_id == issue.id,
            OutboundMessage.text == text,
            OutboundMessage.status.in_(
                [OutboundStatus.pending.value, OutboundStatus.sent.value]
            ),
        )
        .limit(1)
    )
    if duplicate is not None:
        logger.info("Admin DM suppressed (duplicate) for issue %s", issue.ref_id)
        return None
    language = None
    source = await session.get(Message, issue.source_message_id) if issue.source_message_id else None
    if source is not None:
        extraction = await session.scalar(
            select(MessageExtraction).where(MessageExtraction.message_id == source.id)
        )
        if extraction is not None:
            language = extraction.language
    return await _enqueue_outbound(
        session,
        kind=OutboundKind.admin_dm.value,
        text=text,
        channel_id=destination,
        channel_type="private",
        provider="waha",
        language=language,
        issue_id=issue.id,
        reporter_id=reporter.id,
        message_id=None,
        admin_id=admin.id,
        reply_to=None,
        settings=settings,
        comm_kind=CommunicationKind.admin_dm.value,
    )


async def enqueue_followup(
    session: AsyncSession,
    *,
    issue: Issue,
    reporter: Reporter,
    extraction: MessageExtraction,
    settings,
) -> tuple[OutboundMessage | None, ConversationContext | None]:
    """Queue an automated private follow-up asking for missing information.

    Rules (all required, database-checked):
    - ``whatsapp_auto_followup_enabled`` must be on.
    - The extraction must actually be missing information.
    - The reporter must have a reliable private destination.
    - Per-issue follow-up count and cooldown must be respected.
    - No WAITING_FOR_REPORTER context may already be open for the pair.
    """
    if not settings.whatsapp_auto_followup_enabled:
        return None, None
    missing = (extraction.missing_information or "").strip()
    if not missing:
        return None, None
    destination = reporter_private_jid(reporter)
    if not destination:
        return None, None

    now = datetime.now(timezone.utc)
    existing_context = await session.scalar(
        select(ConversationContext.id).where(
            ConversationContext.reporter_id == reporter.id,
            ConversationContext.issue_id == issue.id,
            ConversationContext.state == "WAITING_FOR_REPORTER",
        )
    )
    if existing_context is not None:
        return None, None

    existing_outbound = await session.scalar(
        select(OutboundMessage.id).where(
            OutboundMessage.kind == OutboundKind.followup.value,
            OutboundMessage.issue_id == issue.id,
            OutboundMessage.status == OutboundStatus.pending.value,
        )
    )
    if existing_outbound is not None:
        return None, None

    # Per-issue follow-up limit and cooldown.
    previous = (
        await session.execute(
            select(OutboundMessage.created_at)
            .where(
                OutboundMessage.kind == OutboundKind.followup.value,
                OutboundMessage.issue_id == issue.id,
            )
            .order_by(OutboundMessage.created_at.desc())
            .limit(settings.reporter_followup_max_per_issue + 1)
        )
    ).scalars().all()
    if len(previous) >= settings.reporter_followup_max_per_issue:
        return None, None
    if previous:
        last_created = previous[0]
        if last_created is not None:
            if last_created.tzinfo is None:
                last_created = last_created.replace(tzinfo=timezone.utc)
            if (now - last_created).total_seconds() < settings.reporter_followup_cooldown_minutes * 60:
                return None, None

    context = ConversationContext(
        conversation_id=f"af-{uuid.uuid4().hex[:16]}",
        reporter_id=reporter.id,
        issue_id=issue.id,
        state="WAITING_FOR_REPORTER",
        pending_question="waiting for " + missing,
        missing_information=missing[:200],
        origin="auto_followup",
        expires_at=now + timedelta(hours=settings.conversation_expiry_hours),
    )
    session.add(context)
    await session.flush()
    outbound = await _enqueue_outbound(
        session,
        kind=OutboundKind.followup.value,
        text=followup_text(extraction.language, missing),
        channel_id=destination,
        channel_type="private",
        provider="waha",
        language=extraction.language,
        issue_id=issue.id,
        reporter_id=reporter.id,
        message_id=None,
        admin_id=None,
        reply_to=None,
        settings=settings,
        comm_kind=CommunicationKind.followup.value,
    )
    context.last_outgoing_message_id = (
        await session.scalar(
            select(CommunicationMessage.id).where(
                CommunicationMessage.outbound_id == outbound.id
            )
        )
    )
    await session.flush()
    return outbound, context
