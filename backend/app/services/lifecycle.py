"""Issue lifecycle engine: validated transitions, assignment, resolution.

Conventional code only - the AI never changes administrative state. Every
state change appends an ``IssueStatusEvent`` (source of truth for status
history) and an ``IssueActivity`` row (dashboard timeline). Resolution
optionally queues the WhatsApp resolution notification through the existing
outbox, preserving the behavior verified in M3.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import (
    Admin,
    Issue,
    IssueActivity,
    IssueComment,
    IssueStatus,
    IssueStatusEvent,
)
from app.notifications.service import enqueue_resolution_notification
from app.services import followups

logger = logging.getLogger(__name__)

# Allowed lifecycle transitions (ISSUE_LIFECYCLE.md, section 2).
# NEW -> RESOLVED is deliberately not in this map: resolving goes through the
# explicit admin confirmation dialog of the resolve action instead of the
# generic status endpoint.
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    IssueStatus.new.value: {IssueStatus.assigned.value, IssueStatus.in_progress.value, IssueStatus.waiting.value},
    IssueStatus.assigned.value: {IssueStatus.in_progress.value, IssueStatus.waiting.value, IssueStatus.resolved.value},
    IssueStatus.in_progress.value: {IssueStatus.waiting.value, IssueStatus.resolved.value, IssueStatus.assigned.value},
    IssueStatus.waiting.value: {IssueStatus.in_progress.value, IssueStatus.resolved.value, IssueStatus.assigned.value},
    IssueStatus.resolved.value: {IssueStatus.closed.value, IssueStatus.in_progress.value},
    IssueStatus.closed.value: {IssueStatus.in_progress.value},
}

RESOLVE_FROM = {
    IssueStatus.new.value,
    IssueStatus.assigned.value,
    IssueStatus.in_progress.value,
    IssueStatus.waiting.value,
}

REOPEN_FROM = {IssueStatus.resolved.value, IssueStatus.closed.value}


def _typename(admin: Admin | None, actor_type: str) -> tuple[str, int | None, str | None]:
    if actor_type == "admin" and admin is not None:
        return "admin", admin.id, admin.name or admin.email
    return actor_type, None, None


async def _record_status_event(
    session: AsyncSession,
    *,
    issue: Issue,
    from_status: str | None,
    to_status: str,
    actor_type: str,
    admin: Admin | None = None,
    note: str | None = None,
) -> IssueStatusEvent:
    event = IssueStatusEvent(
        issue_id=issue.id,
        from_status=from_status,
        to_status=to_status,
        actor=actor_type,
        note=note,
    )
    session.add(event)
    return event


async def _record_activity(
    session: AsyncSession,
    *,
    issue: Issue,
    kind: str,
    actor_type: str,
    admin: Admin | None = None,
    message: str | None = None,
    detail: dict | None = None,
) -> IssueActivity:
    actor_type, actor_id, actor_name = _typename(admin, actor_type)
    activity = IssueActivity(
        issue_id=issue.id,
        kind=kind,
        actor_type=actor_type,
        actor_id=actor_id,
        actor_name=actor_name,
        message=message,
        detail=detail,
    )
    session.add(activity)
    return activity


async def change_status(
    session: AsyncSession,
    *,
    issue: Issue,
    to_status: str,
    admin: Admin,
    note: str | None = None,
    settings=None,
) -> Issue:
    """Validate and apply a status transition, recording history + timeline.

    M4 SLA hooks: IN_PROGRESS records the first response, WAITING starts the
    waiting clock, leaving WAITING ends it, and RESOLVED closes the current
    resolution cycle and cancels outstanding follow-ups.
    """
    settings = settings or get_settings()
    if issue.status == to_status:
        issue.updated_at = datetime.now(timezone.utc)
        await session.flush()
        return issue
    allowed = ALLOWED_TRANSITIONS.get(issue.status, set())
    if to_status not in allowed:
        raise ValueError(f"transition {issue.status} -> {to_status} is not allowed")
    previous = issue.status
    issue.status = to_status
    issue.updated_at = datetime.now(timezone.utc)
    if to_status == IssueStatus.resolved.value:
        issue.resolved_at = datetime.now(timezone.utc)
    await _record_status_event(
        session, issue=issue, from_status=previous, to_status=to_status,
        actor_type="admin", admin=admin, note=note,
    )
    await _record_activity(
        session, issue=issue, kind="status_changed", actor_type="admin", admin=admin,
        message=f"Status changed from {previous} to {to_status}",
        detail={"from": previous, "to": to_status, "note": note},
    )
    # --- M4 SLA/follow-up hooks ---
    if to_status == IssueStatus.in_progress.value:
        await followups.record_first_response(session, issue=issue, settings=settings)
    if to_status == IssueStatus.waiting.value:
        await followups.start_waiting(
            session, issue=issue, admin=admin,
            reason=note or "waiting on external dependency", note=note, settings=settings,
        )
    elif previous == IssueStatus.waiting.value:
        await followups.end_waiting(session, issue=issue, settings=settings)
    if to_status == IssueStatus.resolved.value:
        await followups.record_resolution_cycle(session, issue=issue, note=note, settings=settings)
        await followups.cancel_followups(session, issue=issue, reason="resolved")
    await session.flush()
    logger.info("Issue %s: %s -> %s by %s", issue.ref_id, previous, to_status, admin.email)
    return issue


async def assign_issue(
    session: AsyncSession,
    *,
    issue: Issue,
    assignee: Admin,
    admin: Admin,
    settings=None,
) -> Issue:
    """Assign an issue; NEW -> ASSIGNED when valid, and record history.

    Assignment is a qualifying admin response, so the response SLA is fulfilled
    permanently (reassignment never restarts it).
    """
    settings = settings or get_settings()
    previous_assignee = issue.assignee_id
    was_new = issue.status == IssueStatus.new.value
    issue.assignee_id = assignee.id
    issue.assigned_at = datetime.now(timezone.utc)
    issue.updated_at = datetime.now(timezone.utc)
    if was_new:
        previous_status = issue.status
        issue.status = IssueStatus.assigned.value
        await _record_status_event(
            session, issue=issue, from_status=previous_status,
            to_status=IssueStatus.assigned.value, actor_type="admin", admin=admin,
            note=f"assigned to {assignee.name or assignee.email}",
        )
    await _record_activity(
        session, issue=issue, kind="assigned", actor_type="admin", admin=admin,
        message=f"Assigned to {assignee.name or assignee.email}",
        detail={"assignee_id": assignee.id, "from_assignee_id": previous_assignee},
    )
    await session.flush()
    await followups.record_first_response(session, issue=issue, settings=settings)
    return issue


async def unassign_issue(session: AsyncSession, *, issue: Issue, admin: Admin) -> Issue:
    """Clear the assignee without rewinding progress (open lifecycle decision)."""
    previous_assignee = issue.assignee_id
    issue.assignee_id = None
    issue.assigned_at = None
    issue.updated_at = datetime.now(timezone.utc)
    await _record_activity(
        session, issue=issue, kind="unassigned", actor_type="admin", admin=admin,
        message="Issue unassigned",
        detail={"from_assignee_id": previous_assignee},
    )
    await session.flush()
    return issue


async def resolve_issue(
    session: AsyncSession,
    *,
    issue: Issue,
    admin: Admin,
    note: str | None = None,
    settings,
    notify: bool = True,
) -> Issue:
    """Mark an issue RESOLVED (explicit admin confirmation) and notify."""
    if issue.status == IssueStatus.resolved.value:
        return issue
    if issue.status not in RESOLVE_FROM:
        raise ValueError(f"cannot resolve issue in status {issue.status}")
    previous = issue.status
    issue.status = IssueStatus.resolved.value
    issue.resolved_at = datetime.now(timezone.utc)
    issue.updated_at = datetime.now(timezone.utc)
    await _record_status_event(
        session, issue=issue, from_status=previous, to_status=IssueStatus.resolved.value,
        actor_type="admin", admin=admin, note=note or "resolved via dashboard",
    )
    await _record_activity(
        session, issue=issue, kind="resolved", actor_type="admin", admin=admin,
        message="Issue resolved",
        detail={"from": previous, "note": note},
    )
    # M4: close the current resolution cycle and cancel outstanding follow-ups
    # so no reminder/escalation can fire for a resolved issue.
    await followups.record_resolution_cycle(session, issue=issue, note=note or "resolved via dashboard", settings=settings)
    await followups.cancel_followups(session, issue=issue, reason="resolved")
    if notify and settings.whatsapp_resolution_notify_enabled:
        await enqueue_resolution_notification(session, issue=issue, settings=settings)
    await session.flush()
    logger.info("Issue %s resolved by %s", issue.ref_id, admin.email)
    return issue


async def reopen_issue(
    session: AsyncSession,
    *,
    issue: Issue,
    admin: Admin,
    note: str | None = None,
    settings=None,
) -> Issue:
    """Reopen a resolved/closed issue to IN_PROGRESS with history + timeline.

    M4: the previous resolution cycle stays preserved and a new cycle starts;
    SLA escalation state is reset by ``record_reopen``.
    """
    settings = settings or get_settings()
    if issue.status not in REOPEN_FROM:
        raise ValueError(f"cannot reopen issue in status {issue.status}")
    previous = issue.status
    issue.status = IssueStatus.in_progress.value
    issue.resolved_at = None
    issue.updated_at = datetime.now(timezone.utc)
    await _record_status_event(
        session, issue=issue, from_status=previous, to_status=IssueStatus.in_progress.value,
        actor_type="admin", admin=admin, note=note or "reopened",
    )
    await _record_activity(
        session, issue=issue, kind="reopened", actor_type="admin", admin=admin,
        message="Issue reopened",
        detail={"from": previous, "note": note},
    )
    await followups.record_reopen(session, issue=issue, settings=settings)
    await session.flush()
    logger.info("Issue %s reopened by %s", issue.ref_id, admin.email)
    return issue


async def add_comment(session: AsyncSession, *, issue: Issue, admin: Admin, body: str) -> IssueComment:
    """Add an internal admin note (dashboard-only; never sent to WhatsApp)."""
    comment = IssueComment(
        issue_id=issue.id,
        admin_id=admin.id,
        author_name=admin.name or admin.email,
        body=body,
    )
    session.add(comment)
    await _record_activity(
        session, issue=issue, kind="comment_added", actor_type="admin", admin=admin,
        message="Added an internal note",
        detail={"body": body},
    )
    await session.flush()
    return comment