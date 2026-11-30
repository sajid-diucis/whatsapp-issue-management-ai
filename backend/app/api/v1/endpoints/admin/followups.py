"""Admin follow-up event API: history and authorized manual retry.

Read access requires viewer+; manual retry requires admin+. Retrying re-fans
out dashboard notifications idempotently (unique per event+admin), so a retry
can never create duplicate notifications.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_ADMIN, ROLE_VIEWER, get_db, get_settings, require_roles, require_same_origin
from app.models import FollowupEvent, Issue
from app.services import followups as followups_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/followups", tags=["admin-followups"])


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


async def _event_payload(db: AsyncSession, ev: FollowupEvent, include_issue: bool = False) -> dict:
    issue = await db.get(Issue, ev.issue_id) if include_issue else None
    payload = {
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
        "retry_count": ev.retry_count,
        "due_at": _iso(ev.due_at),
        "scheduled_at": _iso(ev.scheduled_at),
        "executed_at": _iso(ev.executed_at),
        "reason": ev.reason,
        "error_info": ev.error_info,
        "created_at": _iso(ev.created_at),
    }
    if include_issue:
        payload["issue"] = {
            "id": issue.id if issue else None,
            "ref_id": issue.ref_id if issue else None,
            "title": issue.title if issue else None,
            "status": issue.status if issue else None,
            "urgency": issue.urgency if issue else None,
        }
    return payload


@router.get("")
async def list_followups(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
    issue_id: int | None = Query(default=None),
    event_type: str | None = Query(default=None),
    event_status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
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
    items = [await _event_payload(db, ev) for ev in events]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
    }


@router.get("/{event_id}")
async def followup_detail(
    event_id: int,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
):
    ev = await db.get(FollowupEvent, event_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="follow-up event not found")
    return await _event_payload(db, ev, include_issue=True)


@router.post("/{event_id}/retry", dependencies=[Depends(require_same_origin)])
async def retry_followup(
    event_id: int,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_ADMIN)),
    settings=Depends(get_settings),
):
    """Re-deliver an executed event's notifications (idempotent)."""
    ev = await db.get(FollowupEvent, event_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="follow-up event not found")
    issue = await db.get(Issue, ev.issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    try:
        updated = await followups_service.retry_followup_event(db, event=ev, issue=issue, settings=settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    logger.info("Follow-up event %s manually retried", event_id)
    return await _event_payload(db, updated, include_issue=True)
