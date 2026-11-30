"""Context-aware reply handling (CRH) (M5).

When a reporter sends a private message, this service decides whether it is a
reply to an outstanding follow-up question (and which issue it belongs to) as
opposed to a brand-new report. Matching is based on *persistent conversation
context* created when the system or an admin asked a question - never by
blindly attaching every message from the same reporter to the same issue.

Ambiguity is handled conservatively: if several conversations are awaiting a
reply from the same reporter, the message is flagged for admin review instead
of being attached.
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    CommunicationDirection,
    CommunicationKind,
    CommunicationMessage,
    ConversationContext,
    Issue,
    IssueActivity,
    Message,
    Reporter,
)

logger = logging.getLogger(__name__)

ACTIVE_STATES = ("WAITING_FOR_REPORTER", "OPEN")
EXPIRED_STATE = "EXPIRED"


def _as_utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def expire_contexts(
    session: AsyncSession,
    *,
    reporter_id: int | None = None,
    now: datetime | None = None,
) -> int:
    """Mark expired WAITING contexts for a reporter (or all) as EXPIRED."""
    now = now or datetime.now(timezone.utc)
    stmt = select(ConversationContext).where(
        ConversationContext.state.in_(ACTIVE_STATES),
        ConversationContext.expires_at.is_not(None),
        ConversationContext.expires_at <= now,
    )
    if reporter_id is not None:
        stmt = stmt.where(ConversationContext.reporter_id == reporter_id)
    rows = (await session.execute(stmt)).scalars().all()
    for row in rows:
        row.state = EXPIRED_STATE
    if rows:
        await session.flush()
    return len(rows)


async def active_contexts(
    session: AsyncSession,
    *,
    reporter_id: int,
    now: datetime | None = None,
) -> list[ConversationContext]:
    """Active (non-expired) contexts awaiting the reporter."""
    now = now or datetime.now(timezone.utc)
    rows = (
        await session.execute(
            select(ConversationContext)
            .where(
                ConversationContext.reporter_id == reporter_id,
                ConversationContext.state.in_(ACTIVE_STATES),
            )
            .order_by(ConversationContext.created_at)
        )
    ).scalars().all()
    result = []
    for row in rows:
        expires = _as_utc(row.expires_at)
        if expires is not None and expires <= now:
            row.state = EXPIRED_STATE
            continue
        result.append(row)
    if len(result) != len(rows):
        await session.flush()
    return result


async def _record_reply(
    session: AsyncSession,
    *,
    issue_id: int | None,
    reporter: Reporter,
    message: Message,
) -> None:
    row = CommunicationMessage(
        issue_id=issue_id,
        reporter_id=reporter.id,
        direction=CommunicationDirection.inbound.value,
        kind=CommunicationKind.reply.value,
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


async def _append_activity(
    session: AsyncSession,
    *,
    issue_id: int,
    kind: str,
    message: str | None = None,
    detail: dict | None = None,
) -> None:
    activity = IssueActivity(
        issue_id=issue_id,
        kind=kind,
        actor_type="system",
        message=message,
        detail=detail,
    )
    session.add(activity)


async def _apply_reply_to_issue(
    session: AsyncSession,
    *,
    context: ConversationContext,
    issue: Issue | None,
    reporter: Reporter,
    message: Message,
    extraction,
) -> None:
    """Attach a matched reply to its issue and fill genuinely missing facts."""
    await _record_reply(session, issue_id=issue.id if issue else None, reporter=reporter, message=message)
    context.state = "COMPLETED"
    context.last_incoming_message_id = (
        await session.scalar(
            select(CommunicationMessage.id).where(
                CommunicationMessage.message_id == message.id
            )
        )
    )
    await session.flush()
    if issue is None:
        return
    changed = []
    # Only fill fields still missing; never overwrite existing issue data.
    if extraction is not None:
        if not issue.location and extraction.location:
            issue.location = extraction.location
            changed.append("location")
        if not issue.category and extraction.category:
            issue.category = extraction.category
            changed.append("category")
    if changed:
        await _append_activity(
            session,
            issue_id=issue.id,
            kind="info_linked",
            message=f"Follow-up reply added {' and '.join(changed)} to the issue",
            detail={"reporter_id": reporter.id, "message_id": message.id},
        )
    else:
        await _append_activity(
            session,
            issue_id=issue.id,
            kind="info_linked",
            message="Follow-up reply linked to the issue",
            detail={"reporter_id": reporter.id, "message_id": message.id},
        )


async def handle_private_reply(
    session: AsyncSession,
    *,
    message: Message,
    reporter: Reporter,
    extraction,
    now: datetime | None = None,
) -> dict:
    """Classify a private inbound message using active conversation context.

    Returns one of:
    - ``{"action": "linked", "issue_id": ...}``  - exactly one open context
    - ``{"action": "no_context", ...}``          - not a reply to a pending Q
    - ``{"action": "ambiguous", "contexts": n}`` - needs admin review
    - ``{"action": "expired", ...}``             - context found but expired
    """
    now = now or datetime.now(timezone.utc)
    await expire_contexts(session, reporter_id=reporter.id, now=now)
    contexts = await active_contexts(session, reporter_id=reporter.id, now=now)
    if not contexts:
        return {"action": "no_context", "reporter_id": reporter.id}

    if len(contexts) == 1:
        context = contexts[0]
        expires = _as_utc(context.expires_at)
        if expires is not None and expires <= now:
            context.state = EXPIRED_STATE
            await session.flush()
            return {"action": "expired", "reporter_id": reporter.id, "issue_id": context.issue_id}
        issue = await session.get(Issue, context.issue_id) if context.issue_id else None
        await _apply_reply_to_issue(
            session, context=context, issue=issue, reporter=reporter, message=message, extraction=extraction
        )
        return {
            "action": "linked",
            "issue_id": context.issue_id,
            "context_id": context.id,
        }

    # Multiple pending conversations: do not guess; route to admin review.
    for context in contexts:
        context.state = "WAITING_FOR_ADMIN"
    await _record_reply(session, issue_id=None, reporter=reporter, message=message)
    review_note = CommunicationMessage(
        reporter_id=reporter.id,
        direction=CommunicationDirection.inbound.value,
        kind=CommunicationKind.note.value,
        text="Reporter replied while multiple follow-up questions were pending - admin review required",
        channel_id=message.channel_id,
        channel_type=message.channel_type,
        provider=message.provider,
        status="delivered",
    )
    session.add(review_note)
    await session.flush()
    return {"action": "ambiguous", "reporter_id": reporter.id, "contexts": len(contexts)}


async def open_context_for_admin(
    session: AsyncSession,
    *,
    issue: Issue,
    reporter: Reporter,
    pending_question: str,
    missing_information: str | None,
    settings,
    conversation_id: str | None = None,
) -> ConversationContext:
    """Open an admin-created conversation context for a reporter+issue.

    Used by admin DMs that ask a question, so the reporter's reply can be
    routed back to the right issue.
    """
    now = datetime.now(timezone.utc)
    context = ConversationContext(
        conversation_id=conversation_id or f"adm-{uuid.uuid4().hex[:16]}",
        reporter_id=reporter.id,
        issue_id=issue.id,
        state="WAITING_FOR_REPORTER",
        pending_question=pending_question,
        missing_information=(missing_information or "")[:200],
        origin="admin_dm",
        expires_at=now + timedelta(hours=settings.conversation_expiry_hours),
    )
    session.add(context)
    await session.flush()
    return context
