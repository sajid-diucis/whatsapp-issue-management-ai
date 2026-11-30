"""Dashboard overview: real statistics, charts, recent activity."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_VIEWER, get_db, require_roles
from app.models import Issue, IssueActivity, IssueReport, IssueStatus

router = APIRouter(prefix="/dashboard", tags=["admin-dashboard"])

OPEN_STATUSES = [IssueStatus.new.value, IssueStatus.assigned.value, IssueStatus.in_progress.value, IssueStatus.waiting.value]
ACTIVE_STATUSES = [IssueStatus.assigned.value, IssueStatus.in_progress.value, IssueStatus.waiting.value]
OVERDUE_WINDOW_HOURS = 48  # open issue with no update in this window counts as stale/overdue


async def _report_count_for(session: AsyncSession, issue_id: int) -> int:
    return (
        await session.scalar(
            select(func.count()).select_from(IssueReport).where(IssueReport.issue_id == issue_id)
        )
        or 0
    )


@router.get("/overview")
async def overview(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
):
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    stale_before = now - timedelta(hours=OVERDUE_WINDOW_HOURS)

    total = await db.scalar(select(func.count()).select_from(Issue)) or 0
    new_count = await db.scalar(select(func.count()).select_from(Issue).where(Issue.status == IssueStatus.new.value)) or 0
    active = await db.scalar(select(func.count()).select_from(Issue).where(Issue.status.in_(ACTIVE_STATUSES))) or 0
    resolved = await db.scalar(select(func.count()).select_from(Issue).where(Issue.status == IssueStatus.resolved.value)) or 0
    reported_today = await db.scalar(
        select(func.count()).select_from(Issue).where(Issue.created_at >= today_start)
    ) or 0
    overdue = await db.scalar(
        select(func.count())
        .select_from(Issue)
        .where(Issue.status.in_(OPEN_STATUSES), Issue.updated_at < stale_before)
    ) or 0

    # Issues over the last 14 days.
    since = now - timedelta(days=13)
    rows = (
        await db.execute(
            select(func.date(Issue.created_at), func.count())
            .where(Issue.created_at >= since)
            .group_by(func.date(Issue.created_at))
        )
    ).all()
    by_day = {str(day): count for day, count in rows}
    over_time = [
        {"date": (since + timedelta(days=i)).date().isoformat(), "count": by_day.get((since + timedelta(days=i)).date().isoformat(), 0)}
        for i in range(14)
    ]

    by_status = [
        {"status": status, "count": count}
        for status, count in (
            await db.execute(
                select(Issue.status, func.count()).group_by(Issue.status)
            )
        ).all()
    ]
    by_category = [
        {"category": category or "uncategorized", "count": count}
        for category, count in (
            await db.execute(
                select(Issue.category, func.count()).group_by(Issue.category)
            )
        ).all()
    ]
    by_urgency = [
        {"urgency": urgency or "unknown", "count": count}
        for urgency, count in (
            await db.execute(
                select(Issue.urgency, func.count()).group_by(Issue.urgency)
            )
        ).all()
    ]

    recent_rows = (
        (
            await db.execute(
                select(Issue).order_by(Issue.updated_at.desc()).limit(10)
            )
        ).scalars()
    ).all()
    recent_issues = []
    for issue in recent_rows:
        recent_issues.append(
            {
                "id": issue.id,
                "ref_id": issue.ref_id,
                "title": issue.title,
                "category": issue.category,
                "location": issue.location,
                "urgency": issue.urgency,
                "status": issue.status,
                "report_count": await _report_count_for(db, issue.id),
                "created_at": issue.created_at.isoformat() if issue.created_at else None,
                "updated_at": issue.updated_at.isoformat() if issue.updated_at else None,
            }
        )

    return {
        "cards": {
            "total": total,
            "new": new_count,
            "active": active,
            "resolved": resolved,
            "overdue": overdue,
            "reported_today": reported_today,
        },
        "overdue_window_hours": OVERDUE_WINDOW_HOURS,
        "charts": {
            "over_time": over_time,
            "by_status": by_status,
            "by_category": by_category,
            "by_urgency": by_urgency,
        },
        "recent_issues": recent_issues,
    }


@router.get("/activity")
async def activity(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
    limit: int = 20,
):
    rows = (
        await db.execute(
            select(IssueActivity).order_by(IssueActivity.created_at.desc()).limit(min(limit, 100))
        )
    ).scalars().all()
    items = []
    issue_ids = {r.issue_id for r in rows}
    issues = {}
    if issue_ids:
        issues = {
            i.id: i
            for i in (
                await db.execute(select(Issue).where(Issue.id.in_(issue_ids)))
            ).scalars()
        }
    for row in rows:
        issue = issues.get(row.issue_id)
        items.append(
            {
                "id": row.id,
                "kind": row.kind,
                "message": row.message,
                "actor_name": row.actor_name,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "issue_id": row.issue_id,
                "issue_ref": issue.ref_id if issue else None,
                "issue_title": issue.title if issue else None,
            }
        )
    return {"items": items}