"""M4 follow-up engine: reminders, breaches, escalation, waiting, cancellation.

Deterministic rule-based engine. The periodic worker pass (``evaluate_open_issues``)
runs on a schedule and creates idempotent ``FollowupEvent`` rows plus dashboard
``AdminNotification`` rows. Every event carries a stable ``idempotency_key``
(``issue_id:rule:level:due_at``) backed by a unique constraint; inserts use a
SAVEPOINT so concurrent/repeated runs can never duplicate a scheduled action.

Resolution and closure cancel outstanding events so no notification fires for
a finished issue. A single failing issue never stops the pass.

WhatsApp: SLA notifications target administrators and the system stores no
admin phone numbers, so outbound WhatsApp stays disabled; if the flag is on
without a configured recipient the event records ``skipped_unconfigured``
instead of silently doing nothing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Admin,
    AdminNotification,
    FollowupEvent,
    Issue,
    IssueActivity,
    IssueSla,
    IssueStatus,
    ResolutionCycle,
    SlaPolicy,
)
from app.services import sla as sla_service

logger = logging.getLogger(__name__)

# Event types (spec section 16)
EVT_SLA_STARTED = "SLA_STARTED"
EVT_RESPONSE_REMINDER = "RESPONSE_REMINDER"
EVT_RESPONSE_BREACH = "RESPONSE_BREACH"
EVT_RESOLUTION_REMINDER = "RESOLUTION_REMINDER"
EVT_RESOLUTION_BREACH = "RESOLUTION_BREACH"
EVT_ASSIGNMENT_REMINDER = "ASSIGNMENT_REMINDER"
EVT_ESCALATION = "ESCALATION"
EVT_WAITING_STARTED = "WAITING_STARTED"
EVT_WAITING_REMINDER = "WAITING_REMINDER"
EVT_WAITING_ENDED = "WAITING_ENDED"
EVT_FOLLOWUP_CANCELLED = "FOLLOWUP_CANCELLED"
EVT_NOTIFICATION_FAILED = "NOTIFICATION_FAILED"
EVT_ISSUE_REOPENED = "ISSUE_REOPENED"

OPEN_STATUSES = {
    IssueStatus.new.value,
    IssueStatus.assigned.value,
    IssueStatus.in_progress.value,
    IssueStatus.waiting.value,
}

DUE_SOON_MINUTES_DEFAULT = 60


def utcnow() -> datetime:
    return sla_service.utcnow()


# --------------------------------------------------------------------------- #
# lifecycle integration helpers
# --------------------------------------------------------------------------- #
async def ensure_issue_sla(session: AsyncSession, *, issue: Issue, settings) -> IssueSla:
    """Create/refresh the per-issue SLA clock (deadlines derived from policy)."""
    sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
    policies = await _load_policies(session)
    policy = sla_service.policy_for_urgency(issue.urgency, policies, settings.sla_default_policies)
    created = sla_service.as_utc(issue.created_at) or utcnow()
    if sla is None:
        sla = IssueSla(
            issue_id=issue.id,
            response_deadline=sla_service.compute_response_deadline(created, policy),
            resolution_deadline=sla_service.compute_resolution_deadline(created, policy),
            escalation_level=0,
        )
        session.add(sla)
        await session.flush()
        await _record_event(
            session,
            issue_id=issue.id,
            rule_id="sla_started",
            event_type=EVT_SLA_STARTED,
            sla_type=None,
            level=0,
            due_at=created,
            scheduled_at=created,
            status="executed",
            idempotency_key=f"{issue.id}:sla_started:0:{created.isoformat()}",
            reason=f"created (urgency={issue.urgency or 'unknown'})",
        )
        await _record_activity(session, issue.id, "sla_started", "SLA tracking started")
    else:
        if sla.response_deadline is None:
            sla.response_deadline = sla_service.compute_response_deadline(created, policy)
        if sla.resolution_deadline is None:
            sla.resolution_deadline = sla_service.compute_resolution_deadline(created, policy)
        await session.flush()
    return sla


async def record_first_response(session: AsyncSession, *, issue: Issue, settings) -> None:
    """Mark the response SLA fulfilled on a qualifying admin action.

    Stored permanently; reassignment never restarts it.
    """
    sla = await ensure_issue_sla(session, issue=issue, settings=settings)
    if sla.first_response_at is None:
        now = utcnow()
        sla.first_response_at = now
        # The deadline is kept for audit/compliance; the engine ignores it
        # once first_response_at is set, so this never restarts or re-breaches.
        await session.flush()
        await _record_activity(session, issue.id, "response_recorded", "Response SLA fulfilled")


async def start_waiting(session, *, issue, admin, reason, note, settings) -> None:
    sla = await ensure_issue_sla(session, issue=issue, settings=settings)
    if sla.waiting_started_at is None:
        now = utcnow()
        sla.waiting_started_at = now
        sla.waiting_reason = reason or "waiting on external dependency"
        sla.waiting_note = note
        sla.waiting_admin_id = admin.id if admin else None
        await session.flush()
        await _record_event(
            session,
            issue_id=issue.id,
            rule_id="waiting_started",
            event_type=EVT_WAITING_STARTED,
            sla_type="waiting",
            level=0,
            due_at=now,
            scheduled_at=now,
            status="executed",
            idempotency_key=f"{issue.id}:waiting_started:0:{now.isoformat()}",
            reason=sla.waiting_reason,
        )
        await _record_activity(session, issue.id, "waiting_started", f"Waiting: {sla.waiting_reason}")


async def end_waiting(session, *, issue, settings) -> None:
    sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
    if sla is None or sla.waiting_started_at is None:
        return
    started = sla.waiting_started_at
    sla.waiting_started_at = None
    sla.waiting_reason = None
    sla.waiting_note = None
    await session.flush()
    await _record_event(
        session,
        issue_id=issue.id,
        rule_id="waiting_ended",
        event_type=EVT_WAITING_ENDED,
        sla_type="waiting",
        level=0,
        due_at=utcnow(),
        scheduled_at=utcnow(),
        status="executed",
        idempotency_key=f"{issue.id}:waiting_ended:0:{started.isoformat()}",
    )
    await _record_activity(session, issue.id, "waiting_ended", "Waiting period ended")


async def record_resolution_cycle(session, *, issue, note, settings) -> None:
    """Close the current resolution cycle (preserved on reopen)."""
    sla = await ensure_issue_sla(session, issue=issue, settings=settings)
    resolved_at = utcnow()
    started = sla_service.as_utc(issue.created_at) or resolved_at
    if sla.resolution_cycle > 0:
        # Cycle N began at its own started_at (reopen), not the original
        # creation time, so the recorded duration is accurate per cycle.
        prev = await session.scalar(
            select(ResolutionCycle).where(
                ResolutionCycle.issue_id == issue.id,
                ResolutionCycle.cycle_number == sla.resolution_cycle,
                ResolutionCycle.resolved_at.is_(None),
            )
        )
        if prev is not None and prev.started_at is not None:
            started = sla_service.as_utc(prev.started_at)
    duration = int((resolved_at - started).total_seconds())
    await _insert_cycle(
        session,
        issue_id=issue.id,
        cycle_number=sla.resolution_cycle,
        started_at=started,
        resolved_at=resolved_at,
        duration=duration,
        note=note,
    )


async def record_reopen(session, *, issue, settings) -> None:
    """Begin a new resolution cycle on reopen (history preserved)."""
    sla = await ensure_issue_sla(session, issue=issue, settings=settings)
    now = utcnow()
    prev = await session.scalar(
        select(ResolutionCycle)
        .where(ResolutionCycle.issue_id == issue.id, ResolutionCycle.resolved_at.is_not(None))
        .order_by(ResolutionCycle.cycle_number.desc())
    )
    if prev is not None:
        prev.reopened_at = now
    next_cycle = sla.resolution_cycle + 1
    sla.resolution_cycle = next_cycle
    policies = await _load_policies(session)
    policy = sla_service.policy_for_urgency(issue.urgency, policies, settings.sla_default_policies)
    sla.resolution_deadline = sla_service.compute_resolution_deadline(now, policy)
    sla.waiting_started_at = None
    sla.waiting_reason = None
    sla.escalation_level = 0
    sla.last_escalation_at = None
    # Restart reminder clocks for the new cycle (spec: restart follow-up rules).
    sla.last_reminder_at = None
    sla.waiting_reminder_last_at = None
    await session.flush()
    await _insert_cycle(session, issue_id=issue.id, cycle_number=next_cycle, started_at=now,
                        resolved_at=None, duration=None, note=None)
    await _record_event(
        session,
        issue_id=issue.id,
        rule_id="issue_reopened",
        event_type=EVT_ISSUE_REOPENED,
        sla_type=None,
        level=0,
        due_at=now,
        scheduled_at=now,
        status="executed",
        idempotency_key=f"{issue.id}:issue_reopened:0:{now.isoformat()}",
        reason=f"resolution cycle #{next_cycle}",
    )
    await _record_activity(session, issue.id, "sla_restarted", f"Resolution cycle #{next_cycle} started")


async def cancel_followups(session, *, issue, reason) -> None:
    """Cancel all outstanding scheduled events (resolve/close)."""
    pending = list(
        (
            await session.execute(
                select(FollowupEvent).where(
                    FollowupEvent.issue_id == issue.id, FollowupEvent.status == "scheduled"
                )
            )
        ).scalars()
    )
    for ev in pending:
        ev.status = "cancelled"
        ev.reason = f"{ev.reason or ''} ({reason})".strip() or reason
    if pending:
        await session.flush()
        await _record_event(
            session,
            issue_id=issue.id,
            rule_id="followup_cancelled",
            event_type=EVT_FOLLOWUP_CANCELLED,
            sla_type=None,
            level=0,
            due_at=utcnow(),
            scheduled_at=utcnow(),
            status="executed",
            idempotency_key=f"{issue.id}:followup_cancelled:0:{utcnow().isoformat()}",
            reason=reason,
        )
        await _record_activity(session, issue.id, "followup_cancelled", f"Follow-ups cancelled: {reason}")


async def _insert_cycle(session, *, issue_id, cycle_number, started_at, resolved_at, duration, note) -> None:
    row = await session.scalar(
        select(ResolutionCycle).where(
            ResolutionCycle.issue_id == issue_id,
            ResolutionCycle.cycle_number == cycle_number,
        )
    )
    if row is not None:
        # A cycle opened on reopen is still open: close it with this resolve.
        if resolved_at is not None and row.resolved_at is None:
            row.resolved_at = resolved_at
            row.resolution_duration_seconds = duration
            row.resolution_note = note
            try:
                async with session.begin_nested():
                    await session.flush()
            except IntegrityError:
                pass
        return
    session.add(
        ResolutionCycle(
            issue_id=issue_id,
            cycle_number=cycle_number,
            started_at=started_at,
            resolved_at=resolved_at,
            resolution_duration_seconds=duration,
            resolution_note=note,
        )
    )
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        # A concurrent worker inserted the same cycle; savepoint rollback keeps
        # the surrounding transaction usable.
        pass


# --------------------------------------------------------------------------- #
# idempotent event recording (SAVEPOINT + unique key)
# --------------------------------------------------------------------------- #
async def _record_event(session: AsyncSession, **kw) -> FollowupEvent | None:
    """Insert a follow-up event idempotently.

    Returns the created row, or ``None`` when a row with the same idempotency
    key already exists (concurrent run / retry). Uses a SAVEPOINT so a
    duplicate does not poison the surrounding transaction.
    """
    key = kw["idempotency_key"]
    existing = await session.scalar(select(FollowupEvent.id).where(FollowupEvent.idempotency_key == key))
    if existing is not None:
        return None
    ev = FollowupEvent(**kw)
    session.add(ev)
    try:
        async with session.begin_nested():
            await session.flush()
        return ev
    except IntegrityError:
        logger.warning("Duplicate follow-up event suppressed (key=%s)", key)
        return None


async def _record_activity(session: AsyncSession, issue_id: int, kind: str, message: str) -> None:
    session.add(
        IssueActivity(
            issue_id=issue_id,
            kind=kind,
            actor_type="system",
            message=message,
        )
    )


async def _load_policies(session: AsyncSession) -> dict[str, SlaPolicy]:
    rows = (await session.execute(select(SlaPolicy))).scalars().all()
    return {row.urgency: row for row in rows}


def _due_key(issue_id: int, rule: str, level: int, due_at: datetime) -> str:
    return f"{issue_id}:{rule}:{level}:{due_at.isoformat()}"


def _escalation_levels_to_create(now, created, policy, max_level) -> list[tuple[int, datetime]]:
    """Which escalation levels are due right now (level 1..max)."""
    out = []
    base = created + policy.first_escalation_delta
    for level in range(1, max_level + 1):
        due = base if level == 1 else base + policy.repeat_escalation_delta * (level - 1)
        if now >= due:
            out.append((level, due))
    return out


async def retry_followup_event(session, *, event: FollowupEvent, issue: Issue, settings) -> FollowupEvent:
    """Manually re-run notification delivery for an event (idempotent).

    Re-resolves the recipients for the event's escalation level and re-fans out
    dashboard notifications; duplicate rows are suppressed by the unique
    (followup_event_id, admin_id) constraint, so retries cannot spam.
    """
    if event.status not in ("executed",):
        raise ValueError(f"cannot retry event in status {event.status}")
    level = event.level or 1
    recipients = await _resolve_recipients(session, issue=issue, settings=settings)
    recipient_type, admin_ids = recipients.get(level, ("unconfigured", []))
    event.recipient_type = recipient_type
    if recipient_type == "unconfigured":
        await _fanout(
            session, event, issue, kind="escalation",
            title=f"Escalated (level {level})",
            body=f"{issue.ref_id}: escalated to {recipient_type}.",
            admin_ids=[], settings=settings, unconfigured=True,
        )
    else:
        await _fanout(
            session, event, issue, kind="escalation",
            title=f"Escalated (level {level})",
            body=f"{issue.ref_id}: escalated to {recipient_type}.",
            admin_ids=admin_ids, settings=settings,
        )
    event.retry_count += 1
    await session.flush()
    return event


async def _all_admin_ids(session) -> list[int]:
    return list((await session.execute(select(Admin.id).where(Admin.is_active.is_(True)))).scalars())


async def _admin_ids_by_role(session, role) -> list[int]:
    return list(
        (
            await session.execute(
                select(Admin.id).where(Admin.role == role, Admin.is_active.is_(True))
            )
        ).scalars()
    )


async def _fanout(session, ev, issue, *, kind, title, body, admin_ids, settings, unconfigured=False) -> None:
    if unconfigured:
        super_ids = await _admin_ids_by_role(session, "super_admin")
        ev.recipient_type = "unconfigured"
        ev.delivery_status = "skipped_unconfigured"
        if settings.sla_notifications_enabled:
            await _notify(session, ev, issue, kind="unconfigured",
                          title="Escalation recipient not configured",
                          body=f"{issue.ref_id}: {body}", admin_ids=super_ids)
        return
    if not settings.sla_notifications_enabled or not admin_ids:
        ev.delivery_status = "skipped"
        return
    ev.delivery_status = "delivered"
    await _notify(session, ev, issue, kind=kind, title=title, body=body, admin_ids=admin_ids)


async def _notify(session, ev, issue, *, kind, title, body, admin_ids) -> None:
    for admin_id in admin_ids:
        session.add(
            AdminNotification(
                admin_id=admin_id,
                followup_event_id=ev.id,
                issue_id=issue.id,
                kind=kind,
                title=title,
                body=body,
                level=ev.level,
            )
        )


async def _resolve_recipients(session, *, issue, settings) -> dict[int, tuple[str, list[int]]]:
    targets: dict[int, tuple[str, list[int]]] = {}
    if issue.assignee_id is not None:
        targets[1] = ("assigned_admin", [issue.assignee_id])
    else:
        targets[1] = ("admin_group", await _all_admin_ids(session))
    targets[2] = ("super_admin", await _admin_ids_by_role(session, "super_admin"))
    email = (settings.sla_escalation_recipient_email or "").strip().lower()
    if email:
        admin = await session.scalar(select(Admin).where(Admin.email == email, Admin.is_active.is_(True)))
        targets[3] = ("escalation_recipient", [admin.id] if admin else [])
    else:
        targets[3] = ("unconfigured", [])
    return targets


# --------------------------------------------------------------------------- #
# periodic evaluation (called by the follow-up worker)
# --------------------------------------------------------------------------- #
async def evaluate_open_issues(session: AsyncSession, *, settings, now: Optional[datetime] = None) -> int:
    """Evaluate open issues against their SLA clocks; returns events created.

    Idempotent and resilient: repeated runs create nothing new; one failing
    issue is logged and skipped. Caller commits.
    """
    if not settings.sla_enabled:
        return 0
    now = sla_service.as_utc(now) or utcnow()
    policies = await _load_policies(session)
    issues = (
        await session.execute(
            select(Issue).where(Issue.status.in_(list(OPEN_STATUSES)))
        )
    ).scalars().all()
    created_events = 0
    for issue in issues:
        try:
            created_events += await _evaluate_one(
                session, issue=issue, policies=policies, settings=settings, now=now
            )
        except Exception:  # noqa: BLE001 - one bad issue must not stop the pass
            logger.exception("SLA evaluation failed for issue %s", issue.id)
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001
                pass
    return created_events


async def _evaluate_one(session, *, issue, policies, settings, now) -> int:
    sla = await ensure_issue_sla(session, issue=issue, settings=settings)
    policy = sla_service.policy_for_urgency(issue.urgency, policies, settings.sla_default_policies)
    created = sla_service.as_utc(issue.created_at) or now
    count = 0

    # --- assignment reminder (Rule 1) -------------------------------------
    if issue.assignee_id is None and issue.status != IssueStatus.waiting.value:
        reminder_due = created + policy.first_reminder_delta
        if now >= reminder_due:
            ev = await _record_event(
                session, issue_id=issue.id, rule_id="assignment_reminder",
                event_type=EVT_ASSIGNMENT_REMINDER, sla_type="assignment", level=0,
                due_at=reminder_due, scheduled_at=reminder_due, status="executed",
                idempotency_key=_due_key(issue.id, "assignment_reminder", 0, reminder_due),
                recipient_type="admin_group", reason="no assignee",
            )
            if ev is not None:
                count += 1
                await _fanout(session, ev, issue, kind="reminder",
                              title="Issue unassigned",
                              body=f"{issue.ref_id}: no assignee; please pick this up.",
                              admin_ids=await _all_admin_ids(session), settings=settings)

    # --- escalation ladder (Rule 4) ---------------------------------------
    escalate = issue.status != IssueStatus.waiting.value or not settings.sla_pause_escalation_on_waiting
    if escalate:
        recipients = await _resolve_recipients(session, issue=issue, settings=settings)
        levels = _escalation_levels_to_create(now, created, policy, settings.sla_max_escalation_level)
        for level, due in levels:
            response_done = sla.first_response_at is not None or issue.status == IssueStatus.in_progress.value
            rule = f"resolution_escalation_l{level}" if response_done else f"response_escalation_l{level}"
            sla_type = "resolution" if response_done else "response"
            ev = await _record_event(
                session, issue_id=issue.id, rule_id=rule, event_type=EVT_ESCALATION,
                sla_type=sla_type, level=level, due_at=due, scheduled_at=due,
                status="executed",
                idempotency_key=_due_key(issue.id, rule, level, due),
                recipient_type=recipients.get(level, ("unconfigured", []))[0],
                reason=f"escalation level {level}",
            )
            if ev is None:
                continue
            count += 1
            if sla.escalation_level < level:
                sla.escalation_level = level
                sla.escalated_at = now
                sla.last_escalation_at = now
            recipient_type, admin_ids = recipients.get(level, ("unconfigured", []))
            await _fanout(session, ev, issue, kind="escalation",
                          title=f"Escalated (level {level})",
                          body=f"{issue.ref_id}: escalated to {recipient_type}.",
                          admin_ids=admin_ids, settings=settings,
                          unconfigured=(recipient_type == "unconfigured"))

    # --- response clock (Rule 2) ------------------------------------------
    if sla.first_response_at is None and issue.status != IssueStatus.waiting.value:
        deadline = sla_service.as_utc(sla.response_deadline) or sla_service.compute_response_deadline(created, policy)
        reminder_due = created + policy.first_reminder_delta
        # Dedup is enforced by the idempotency key; the shared reminder
        # timestamp used to let one clock suppress the other.
        if now >= reminder_due:
            ev = await _record_event(
                session, issue_id=issue.id, rule_id="response_reminder",
                event_type=EVT_RESPONSE_REMINDER, sla_type="response", level=0,
                due_at=reminder_due, scheduled_at=reminder_due, status="executed",
                idempotency_key=_due_key(issue.id, "response_reminder", 0, reminder_due),
                recipient_type="assigned_admin" if issue.assignee_id else "admin_group",
                reason="no admin response yet",
            )
            if ev is not None:
                count += 1
                sla.last_reminder_at = now
                admin_ids = [issue.assignee_id] if issue.assignee_id else await _all_admin_ids(session)
                await _fanout(session, ev, issue, kind="reminder",
                              title="Response reminder",
                              body=f"{issue.ref_id}: awaiting first admin response before {deadline.isoformat()}.",
                              admin_ids=admin_ids, settings=settings)
        if now > deadline:
            ev = await _record_event(
                session, issue_id=issue.id, rule_id="response_breach",
                event_type=EVT_RESPONSE_BREACH, sla_type="response", level=0,
                due_at=deadline, scheduled_at=deadline, status="executed",
                idempotency_key=_due_key(issue.id, "response_breach", 0, deadline),
                recipient_type="admin_group", reason="response SLA breached",
            )
            if ev is not None:
                count += 1
                await _fanout(session, ev, issue, kind="breach",
                              title="Response SLA breached",
                              body=f"{issue.ref_id}: response deadline {deadline.isoformat()} missed.",
                              admin_ids=await _all_admin_ids(session), settings=settings)

    # --- resolution clock (Rule 3) ----------------------------------------
    if issue.status not in (IssueStatus.resolved.value, IssueStatus.closed.value):
        deadline = sla_service.as_utc(sla.resolution_deadline) or sla_service.compute_resolution_deadline(created, policy)
        reminder_due = created + policy.first_reminder_delta
        if now >= reminder_due:
            ev = await _record_event(
                session, issue_id=issue.id, rule_id="resolution_reminder",
                event_type=EVT_RESOLUTION_REMINDER, sla_type="resolution", level=0,
                due_at=reminder_due, scheduled_at=reminder_due, status="executed",
                idempotency_key=_due_key(issue.id, "resolution_reminder", 0, reminder_due),
                recipient_type="assigned_admin" if issue.assignee_id else "admin_group",
                reason="issue still open",
            )
            if ev is not None:
                count += 1
                sla.last_reminder_at = now
                admin_ids = [issue.assignee_id] if issue.assignee_id else await _all_admin_ids(session)
                await _fanout(session, ev, issue, kind="reminder",
                              title="Resolution reminder",
                              body=f"{issue.ref_id}: still open; resolution target {deadline.isoformat()}.",
                              admin_ids=admin_ids, settings=settings)
        if now > deadline:
            ev = await _record_event(
                session, issue_id=issue.id, rule_id="resolution_breach",
                event_type=EVT_RESOLUTION_BREACH, sla_type="resolution", level=0,
                due_at=deadline, scheduled_at=deadline, status="executed",
                idempotency_key=_due_key(issue.id, "resolution_breach", 0, deadline),
                recipient_type="admin_group", reason="resolution SLA breached",
            )
            if ev is not None:
                count += 1
                await _fanout(session, ev, issue, kind="breach",
                              title="Resolution SLA breached",
                              body=f"{issue.ref_id}: resolution deadline {deadline.isoformat()} missed.",
                              admin_ids=await _all_admin_ids(session), settings=settings)

    # --- waiting follow-up (Rule 5) ---------------------------------------
    if issue.status == IssueStatus.waiting.value and sla.waiting_started_at is not None:
        interval = timedelta(minutes=int(settings.sla_waiting_reminder_interval_minutes))
        last = sla_service.as_utc(sla.waiting_reminder_last_at) or sla_service.as_utc(sla.waiting_started_at)
        next_due = last + interval
        if now >= next_due:
            ev = await _record_event(
                session, issue_id=issue.id, rule_id="waiting_reminder",
                event_type=EVT_WAITING_REMINDER, sla_type="waiting", level=0,
                due_at=next_due, scheduled_at=next_due, status="executed",
                idempotency_key=_due_key(issue.id, "waiting_reminder", 0, next_due),
                recipient_type="assigned_admin" if issue.assignee_id else "admin_group",
                reason=sla.waiting_reason or "waiting",
            )
            if ev is not None:
                count += 1
                sla.waiting_reminder_last_at = now
                admin_ids = [issue.assignee_id] if issue.assignee_id else await _all_admin_ids(session)
                await _fanout(session, ev, issue, kind="waiting",
                              title="Waiting follow-up",
                              body=f"{issue.ref_id}: waiting ({sla.waiting_reason or 'external dependency'}).",
                              admin_ids=admin_ids, settings=settings)

    return count
