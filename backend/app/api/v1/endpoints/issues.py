"""Minimal admin endpoints for authorized issue status transitions.

Full issue management (assignment, escalation, dashboard) is a later milestone;
this milestone only provides the authorized ``RESOLVED`` transition so that
resolution notifications are provably admin-triggered. Authentication is a
configured shared API key (``X-Admin-Key`` header); real authentication and
authorization arrive with the dashboard milestone.
"""

import logging
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_settings
from app.core.config import Settings
from app.models import Issue, IssueReport, IssueStatus, IssueStatusEvent
from app.notifications.service import enqueue_resolution_notification

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/issues", tags=["issues"])

ADMIN_KEY_HEADER = "X-Admin-Key"


def _require_admin(settings: Settings, x_admin_key: str | None) -> None:
    """Enforce the configured admin shared key (constant-time comparison)."""
    if not settings.admin_api_key:
        raise HTTPException(status_code=503, detail="admin API is not configured")
    provided = x_admin_key or ""
    if not secrets.compare_digest(provided, settings.admin_api_key):
        raise HTTPException(status_code=401, detail="invalid admin API key")


class ResolveRequest(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


async def _issue_summary(session: AsyncSession, issue: Issue) -> dict:
    report_count = await session.scalar(
        select(func.count()).select_from(IssueReport).where(IssueReport.issue_id == issue.id)
    )
    return {
        "id": issue.id,
        "ref_id": issue.ref_id,
        "title": issue.title,
        "category": issue.category,
        "location": issue.location,
        "status": issue.status,
        "source_message_id": issue.source_message_id,
        "report_count": report_count or 0,
        "resolved_at": issue.resolved_at.isoformat() if issue.resolved_at else None,
    }


@router.get("/{issue_id}")
async def get_issue(
    issue_id: int,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
    x_admin_key: str | None = Header(default=None, alias=ADMIN_KEY_HEADER),
):
    """Return one issue record (admin-only, for verification)."""
    _require_admin(settings, x_admin_key)
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    return await _issue_summary(db, issue)


@router.post("/{issue_id}/resolve")
async def resolve_issue(
    issue_id: int,
    body: ResolveRequest | None = None,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
    x_admin_key: str | None = Header(default=None, alias=ADMIN_KEY_HEADER),
):
    """Mark an issue RESOLVED (authorized admin action only).

    Records an ``issue_status_events`` audit row and, when resolution
    notifications are enabled, queues a ``resolution`` outbound message. The
    action is idempotent: resolving an already-resolved issue is a no-op and
    never produces a duplicate notification.
    """
    _require_admin(settings, x_admin_key)

    resolved_now = False
    async with db.begin():
        issue = await db.get(Issue, issue_id)
        if issue is None:
            raise HTTPException(status_code=404, detail="issue not found")
        if issue.status != IssueStatus.resolved.value:
            previous_status = issue.status
            issue.status = IssueStatus.resolved.value
            issue.resolved_at = datetime.now(timezone.utc)
            db.add(
                IssueStatusEvent(
                    issue_id=issue.id,
                    from_status=previous_status,
                    to_status=IssueStatus.resolved.value,
                    actor="admin",
                    note=body.note if body else None,
                )
            )
            resolved_now = True
            if settings.whatsapp_resolution_notify_enabled:
                await enqueue_resolution_notification(db, issue=issue, settings=settings)

    if resolved_now:
        logger.info("Issue %s marked resolved by admin", issue.ref_id)
    return await _issue_summary(db, issue)