"""M4 admin SLA API: overview, issue SLA list, policies, and events.

States are derived on demand from stored timestamps via
``app.services.sla`` - never from a manually maintained status field. Policy
timing is editable only by super admins (``sla_policies`` rows); escalation /
waiting / notification policy come from backend configuration and are shown
read-only.
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_SUPER_ADMIN, ROLE_VIEWER, get_db, get_settings, require_roles, require_same_origin
from app.models import Admin, FollowupEvent, Issue, IssueSla, SlaPolicy
from app.services import sla as sla_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sla", tags=["admin-sla"])

OPEN_STATUSES = ["new", "assigned", "in_progress", "waiting"]

SLA_STATES = {
    sla_service.STATE_ON_TRACK,
    sla_service.STATE_DUE_SOON,
    sla_service.STATE_BREACHED,
    sla_service.STATE_ESCALATED,
    sla_service.STATE_PAUSED,
    sla_service.STATE_COMPLETED,
}

class PolicyUpdate(BaseModel):
    policies: list[dict] = Field(min_length=1, max_length=10)


def _validate_policy_row(row: dict) -> None:
    """Reject logically invalid timings (positive durations, sensible order)."""
    try:
        response = int(row.get("response_minutes", 0))
        resolution = int(row.get("resolution_minutes", 0))
        first_reminder = int(row.get("first_reminder_minutes", 0))
        first_escalation = int(row.get("first_escalation_minutes", 0))
        repeat_escalation = int(row.get("repeat_escalation_minutes", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="SLA timings must be integers")
    if response < 0 or resolution < 1 or first_reminder < 0 or first_escalation < 1 or repeat_escalation < 1:
        raise HTTPException(status_code=422, detail="response/resolution/reminder/escalation timings must be positive")
    if first_escalation < first_reminder:
        raise HTTPException(status_code=422, detail="first escalation must not be earlier than the first reminder")


async def _admin_out(session: AsyncSession, admin_id: int | None):
    if admin_id is None:
        return None
    admin = await session.get(Admin, admin_id)
    if admin is None:
        return None
    return {
        "id": admin.id,
        "email": admin.email,
        "name": admin.name,
        "role": admin.role,
        "is_active": admin.is_active,
    }


async def _load_policies(session: AsyncSession) -> dict[str, SlaPolicy]:
    rows = (await session.execute(select(SlaPolicy))).scalars().all()
    return {row.urgency: row for row in rows}


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


async def _state_for(session, issue: Issue, sla: IssueSla | None, policies, settings) -> str:
    if sla is None:
        return sla_service.STATE_ON_TRACK
    return sla_service.determine_state(
        now=datetime.now(timezone.utc),
        issue=issue,
        sla=sla,
        response_deadline=sla_service.as_utc(sla.response_deadline),
        resolution_deadline=sla_service.as_utc(sla.resolution_deadline),
        pause_escalation_on_waiting=settings.sla_pause_escalation_on_waiting,
        continue_resolution_on_waiting=settings.sla_continue_resolution_on_waiting,
    )


def _clock(issue: Issue, sla: IssueSla | None) -> tuple[datetime | None, datetime | None]:
    """(remaining_seconds OR overdue_seconds) active deadline pair."""
    now = datetime.now(timezone.utc)
    if sla is None:
        return None, None
    deadline = None
    response_deadline = sla_service.as_utc(sla.response_deadline)
    resolution_deadline = sla_service.as_utc(sla.resolution_deadline)
    if sla.first_response_at is None and response_deadline is not None:
        deadline = response_deadline
    if resolution_deadline is not None:
        if deadline is None or resolution_deadline < deadline:
            deadline = resolution_deadline
    deadline = sla_service.as_utc(deadline)
    if deadline is None:
        return None, None
    if now < deadline:
        return int((deadline - now).total_seconds()), None
    return None, int((now - deadline).total_seconds())


@router.get("/overview")
async def sla_overview(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
    settings=Depends(get_settings),
):
    """Counts of open issues by derived SLA state + related aggregates."""
    policies = await _load_policies(db)
    issues = (
        await db.execute(select(Issue).where(Issue.status.in_(OPEN_STATUSES)))
    ).scalars().all()
    sla_rows = {
        row.issue_id: row
        for row in (await db.execute(select(IssueSla))).scalars()
    }
    now = datetime.now(timezone.utc)
    counts = {state: 0 for state in SLA_STATES}
    waiting = 0
    unassigned = 0
    overdue = 0
    by_urgency: dict[str, dict] = {}
    for issue in issues:
        sla = sla_rows.get(issue.id)
        state = await _state_for(db, issue, sla, policies, settings)
        counts[state] = counts.get(state, 0) + 1
        if issue.status == "waiting":
            waiting += 1
        if issue.assignee_id is None:
            unassigned += 1
        remaining, overdue_secs = _clock(issue, sla)
        is_overdue = overdue_secs is not None
        if is_overdue:
            overdue += 1
        key = (issue.urgency or "unknown").lower()
        bucket = by_urgency.setdefault(key, {"urgency": key, "open": 0, "overdue": 0})
        bucket["open"] += 1
        if is_overdue:
            bucket["overdue"] += 1
    return {
        "enabled": settings.sla_enabled,
        "on_track": counts.get(sla_service.STATE_ON_TRACK, 0),
        "due_soon": counts.get(sla_service.STATE_DUE_SOON, 0),
        "breached": counts.get(sla_service.STATE_BREACHED, 0),
        "escalated": counts.get(sla_service.STATE_ESCALATED, 0),
        "paused": counts.get(sla_service.STATE_PAUSED, 0),
        "completed": counts.get(sla_service.STATE_COMPLETED, 0),
        "waiting": waiting,
        "unassigned_open": unassigned,
        "overdue": overdue,
        "by_urgency": sorted(by_urgency.values(), key=lambda b: b["open"], reverse=True),
        "evaluated_at": now.isoformat(),
    }


@router.get("/issues")
async def sla_issues(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
    settings=Depends(get_settings),
    sla_state: str | None = Query(default=None),
    urgency: str | None = Query(default=None),
    status: str | None = Query(default=None),
    assignee_id: int | None = Query(default=None),
    escalated: bool | None = Query(default=None),
    unassigned: bool | None = Query(default=None),
    overdue_only: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
    """Paginated open issues with their derived SLA state and deadlines."""
    policies = await _load_policies(db)
    issues = (
        await db.execute(select(Issue).where(Issue.status.in_(OPEN_STATUSES)))
    ).scalars().all()
    sla_rows = {
        row.issue_id: row
        for row in (await db.execute(select(IssueSla))).scalars()
    }
    now = datetime.now(timezone.utc)

    rows = []
    for issue in issues:
        sla = sla_rows.get(issue.id)
        state = await _state_for(db, issue, sla, policies, settings)
        remaining, overdue_secs = _clock(issue, sla)
        if sla_state and state != sla_state:
            continue
        if urgency and (issue.urgency or "unknown").lower() != urgency:
            continue
        if status and issue.status != status:
            continue
        if assignee_id is not None and issue.assignee_id != assignee_id:
            continue
        if escalated is not None and bool(sla is not None and sla.escalation_level >= 1) != escalated:
            continue
        if unassigned is not None and (issue.assignee_id is None) != unassigned:
            continue
        if overdue_only and overdue_secs is None:
            continue
        if search:
            needle = search.lower()
            hay = " ".join(
                str(x) for x in [issue.ref_id, issue.title, issue.description] if x
            ).lower()
            if needle not in hay:
                continue
        rows.append(
            {
                "id": issue.id,
                "ref_id": issue.ref_id,
                "title": issue.title,
                "category": issue.category,
                "location": issue.location,
                "urgency": issue.urgency or "unknown",
                "status": issue.status,
                "assignee": await _admin_out(db, issue.assignee_id),
                "created_at": _iso(issue.created_at),
                "sla_state": state,
                "first_response_at": _iso(sla.first_response_at if sla else None),
                "response_deadline": _iso(sla.response_deadline if sla else None),
                "resolution_deadline": _iso(sla.resolution_deadline if sla else None),
                "escalation_level": sla.escalation_level if sla else 0,
                "waiting_started_at": _iso(sla.waiting_started_at if sla else None),
                "waiting_reason": sla.waiting_reason if sla else None,
                "remaining_seconds": remaining,
                "overdue_seconds": overdue_secs,
            }
        )
    rows.sort(key=lambda r: r["created_at"] or "", reverse=True)
    total = len(rows)
    pages = max(1, (total + page_size - 1) // page_size)
    start = (page - 1) * page_size
    return {
        "items": rows[start : start + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
    }


@router.get("/policies")
async def sla_policies(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
    settings=Depends(get_settings),
):
    rows = (await db.execute(select(SlaPolicy).order_by(SlaPolicy.id))).scalars().all()
    policies = [
        {
            "id": r.id,
            "urgency": r.urgency,
            "enabled": r.enabled,
            "response_minutes": r.response_minutes,
            "resolution_minutes": r.resolution_minutes,
            "first_reminder_minutes": r.first_reminder_minutes,
            "first_escalation_minutes": r.first_escalation_minutes,
            "repeat_escalation_minutes": r.repeat_escalation_minutes,
        }
        for r in rows
    ]
    level3_configured = bool((settings.sla_escalation_recipient_email or "").strip())
    return {
        "policies": policies,
        "escalation": {
            "max_level": settings.sla_max_escalation_level,
            "level1": "assigned_admin",
            "level2": "super_admin",
            "level3": "escalation_recipient",
            "level3_configured": level3_configured,
            "level3_email": (settings.sla_escalation_recipient_email or "").strip() or None,
        },
        "waiting_policy": {
            "pause_escalation_on_waiting": settings.sla_pause_escalation_on_waiting,
            "continue_resolution_on_waiting": settings.sla_continue_resolution_on_waiting,
            "waiting_reminder_interval_minutes": settings.sla_waiting_reminder_interval_minutes,
        },
        "notification_policy": {
            "dashboard_enabled": settings.sla_notifications_enabled,
            "whatsapp_enabled": settings.sla_whatsapp_notifications_enabled,
            "evaluation_interval_seconds": settings.sla_eval_interval_seconds,
            "due_soon_minutes": settings.sla_due_soon_minutes,
        },
    }


@router.patch("/policies", dependencies=[Depends(require_same_origin)])
async def update_sla_policies(
    body: PolicyUpdate,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_SUPER_ADMIN)),
):
    """Update per-urgency SLA timings (super admin only)."""
    updated = []
    rows = {r.urgency: r for r in (await db.execute(select(SlaPolicy))).scalars()}
    for item in body.policies:
        urgency = (item.get("urgency") or "").strip().lower()
        if not urgency:
            raise HTTPException(status_code=422, detail="urgency is required")
        policy = rows.get(urgency)
        if policy is None:
            raise HTTPException(status_code=404, detail=f"no SLA policy for urgency '{urgency}'")
        _validate_policy_row(item)
        policy.response_minutes = int(item.get("response_minutes", policy.response_minutes))
        policy.resolution_minutes = int(item.get("resolution_minutes", policy.resolution_minutes))
        policy.first_reminder_minutes = int(item.get("first_reminder_minutes", policy.first_reminder_minutes))
        policy.first_escalation_minutes = int(item.get("first_escalation_minutes", policy.first_escalation_minutes))
        policy.repeat_escalation_minutes = int(item.get("repeat_escalation_minutes", policy.repeat_escalation_minutes))
        if "enabled" in item:
            policy.enabled = bool(item["enabled"])
        updated.append(urgency)
    await db.commit()
    logger.info("SLA policies updated by super admin: %s", ", ".join(sorted(updated)))
    rows = (await db.execute(select(SlaPolicy).order_by(SlaPolicy.id))).scalars().all()
    return {
        "policies": [
            {
                "id": r.id,
                "urgency": r.urgency,
                "enabled": r.enabled,
                "response_minutes": r.response_minutes,
                "resolution_minutes": r.resolution_minutes,
                "first_reminder_minutes": r.first_reminder_minutes,
                "first_escalation_minutes": r.first_escalation_minutes,
                "repeat_escalation_minutes": r.repeat_escalation_minutes,
            }
            for r in rows
        ]
    }


@router.get("/events")
async def sla_events(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
    issue_id: int | None = Query(default=None),
    event_type: str | None = Query(default=None),
    event_status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
    """Follow-up events (reminders, breaches, escalations) for SLA history."""
    stmt = select(FollowupEvent)
    if issue_id is not None:
        stmt = stmt.where(FollowupEvent.issue_id == issue_id)
    if event_type:
        stmt = stmt.where(FollowupEvent.event_type == event_type)
    if event_status:
        stmt = stmt.where(FollowupEvent.status == event_status)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    stmt = stmt.order_by(FollowupEvent.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    events = (await db.execute(stmt)).scalars().all()
    items = []
    for ev in events:
        issue = await db.get(Issue, ev.issue_id)
        items.append(
            {
                "id": ev.id,
                "issue_id": ev.issue_id,
                "issue_ref": issue.ref_id if issue else None,
                "issue_title": issue.title if issue else None,
                "rule_id": ev.rule_id,
                "event_type": ev.event_type,
                "sla_type": ev.sla_type,
                "level": ev.level,
                "status": ev.status,
                "recipient_type": ev.recipient_type,
                "recipient": ev.recipient,
                "channel": ev.channel,
                "delivery_status": ev.delivery_status,
                "due_at": _iso(ev.due_at),
                "scheduled_at": _iso(ev.scheduled_at),
                "executed_at": _iso(ev.executed_at),
                "reason": ev.reason,
                "error_info": ev.error_info,
                "created_at": _iso(ev.created_at),
            }
        )
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
    }
