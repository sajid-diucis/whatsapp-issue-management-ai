"""Admin dashboard notification center (M4, dashboard channel only).

Marking a notification read only flips ``read_at``; it never changes the
underlying follow-up event's delivery status, so "read" can never be confused
with "delivered". Notifications are scoped to the authenticated admin.
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_VIEWER, get_db, require_roles, require_same_origin
from app.models import AdminNotification, Issue

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/notifications", tags=["admin-notifications"])


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


@router.get("")
async def list_notifications(
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_VIEWER)),
    unread_only: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
    base = select(AdminNotification).where(AdminNotification.admin_id == admin.id)
    if unread_only:
        base = base.where(AdminNotification.read_at.is_(None))
    total = await db.scalar(select(func.count()).select_from(base.subquery())) or 0
    unread = (
        await db.scalar(
            select(func.count())
            .select_from(AdminNotification)
            .where(AdminNotification.admin_id == admin.id, AdminNotification.read_at.is_(None))
        )
        or 0
    )
    stmt = (
        base.order_by(AdminNotification.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).scalars().all()
    items = []
    for n in rows:
        issue = await db.get(Issue, n.issue_id) if n.issue_id else None
        items.append(
            {
                "id": n.id,
                "kind": n.kind,
                "title": n.title,
                "body": n.body,
                "level": n.level,
                "read_at": _iso(n.read_at),
                "created_at": _iso(n.created_at),
                "issue_id": n.issue_id,
                "issue_ref": issue.ref_id if issue else None,
                "issue_title": issue.title if issue else None,
                "followup_event_id": n.followup_event_id,
            }
        )
    return {
        "items": items,
        "unread": unread,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
    }


@router.post("/{notification_id}/read", dependencies=[Depends(require_same_origin)])
async def mark_read(
    notification_id: int,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_VIEWER)),
):
    n = await db.get(AdminNotification, notification_id)
    if n is None or n.admin_id != admin.id:
        raise HTTPException(status_code=404, detail="notification not found")
    if n.read_at is None:
        n.read_at = datetime.now(timezone.utc)
        await db.commit()
    return {"ok": True, "id": n.id}


@router.post("/read-all", dependencies=[Depends(require_same_origin)])
async def mark_all_read(
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_VIEWER)),
):
    await db.execute(
        update(AdminNotification)
        .where(AdminNotification.admin_id == admin.id, AdminNotification.read_at.is_(None))
        .values(read_at=datetime.now(timezone.utc))
    )
    await db.commit()
    return {"ok": True}
