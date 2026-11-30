"""Operational analytics computed from real database records.

Time series are bucketed in Python so the same queries run on PostgreSQL and
on SQLite (tests) - no dialect-specific SQL functions.
"""

from collections import Counter
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_VIEWER, get_db, require_roles
from app.models import Admin, FollowupEvent, Issue, IssueReport, IssueSla, IssueStatus

def _as_utc(value):
    """Normalize naive/tz-aware datetimes to UTC for comparisons (SQLite-safe)."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def _compute_sla_analytics(db: AsyncSession) -> dict:
    """M4 SLA-focused metrics computed from real stored timestamps."""
    now = datetime.now(timezone.utc)

    # Average first response time + response SLA compliance.
    responded_rows = (
        await db.execute(
            select(IssueSla, Issue.created_at)
            .join(Issue, Issue.id == IssueSla.issue_id)
            .where(IssueSla.first_response_at.is_not(None))
        )
    ).all()
    response_hours = []
    compliant = 0
    for sla, created in responded_rows:
        first = _as_utc(sla.first_response_at)
        created_utc = _as_utc(created)
        if first is not None and created_utc is not None:
            response_hours.append((first - created_utc).total_seconds() / 3600.0)
        deadline = _as_utc(sla.response_deadline)
        if deadline is None or first <= deadline:
            compliant += 1
    responded_count = len(responded_rows)
    avg_first_response_hours = round(sum(response_hours) / len(response_hours), 2) if response_hours else None
    response_compliance = round(compliant / responded_count, 4) if responded_count else None

    # Resolution SLA compliance (resolved/closed issues against their deadline).
    resolved_rows = (
        await db.execute(
            select(IssueSla, Issue.resolved_at)
            .join(Issue, Issue.id == IssueSla.issue_id)
            .where(Issue.status.in_(TERMINAL_STATUSES), Issue.resolved_at.is_not(None))
        )
    ).all()
    resolved_count = len(resolved_rows)
    resolved_compliant = 0
    for sla, resolved_at in resolved_rows:
        deadline = _as_utc(sla.resolution_deadline)
        resolved_utc = _as_utc(resolved_at)
        if deadline is None or (resolved_utc is not None and resolved_utc <= deadline):
            resolved_compliant += 1
    resolution_compliance = round(resolved_compliant / resolved_count, 4) if resolved_count else None

    # Breach + escalation event counts.
    sla_breaches = (
        await db.scalar(
            select(func.count())
            .select_from(FollowupEvent)
            .where(FollowupEvent.event_type.in_(["RESPONSE_BREACH", "RESOLUTION_BREACH"]))
        )
        or 0
    )
    escalations = (
        await db.scalar(
            select(func.count())
            .select_from(FollowupEvent)
            .where(FollowupEvent.event_type == "ESCALATION")
        )
        or 0
    )

    # Overdue open issues by priority/category (Python-computed, DB-agnostic).
    open_issues = (
        await db.execute(select(Issue).where(Issue.status.in_(OPEN_STATUSES)))
    ).scalars().all()
    sla_map = {
        row.issue_id: row for row in (await db.execute(select(IssueSla))).scalars()
    }
    overdue_by_priority: Counter[str] = Counter()
    overdue_by_category: Counter[str] = Counter()
    for issue in open_issues:
        sla = sla_map.get(issue.id)
        response_overdue = (
            sla is not None
            and sla.first_response_at is None
            and sla.response_deadline is not None
            and now > _as_utc(sla.response_deadline)
        )
        resolution_overdue = (
            sla is not None
            and sla.resolution_deadline is not None
            and now > _as_utc(sla.resolution_deadline)
        )
        if response_overdue or resolution_overdue:
            overdue_by_priority[(issue.urgency or "unknown").lower()] += 1
            overdue_by_category[issue.category or "uncategorized"] += 1

    # Admin workload: open issues per active assignee.
    workload_counts = dict(
        (
            await db.execute(
                select(Issue.assignee_id, func.count())
                .where(Issue.status.in_(OPEN_STATUSES), Issue.assignee_id.is_not(None))
                .group_by(Issue.assignee_id)
            )
        ).all()
    )
    admins = {a.id: a.email for a in (await db.execute(select(Admin))).scalars()}
    admin_workload = [
        {"admin_id": admin_id, "email": admins.get(admin_id, "unknown"), "open_issues": count}
        for admin_id, count in workload_counts.items()
    ]
    admin_workload.sort(key=lambda w: w["open_issues"], reverse=True)

    # Notification delivery stats from follow-up events.
    delivery_counts = dict(
        (
            await db.execute(
                select(FollowupEvent.delivery_status, func.count()).group_by(FollowupEvent.delivery_status)
            )
        ).all()
    )
    notification_stats = {
        "delivered": delivery_counts.get("delivered", 0),
        "skipped": delivery_counts.get("skipped", 0),
        "skipped_unconfigured": delivery_counts.get("skipped_unconfigured", 0),
        "queued": delivery_counts.get("queued", 0),
        "failed": delivery_counts.get("failed", 0),
    }

    return {
        "avg_first_response_hours": avg_first_response_hours,
        "response_sla_compliance": response_compliance,
        "resolution_sla_compliance": resolution_compliance,
        "sla_breaches": sla_breaches,
        "escalations": escalations,
        "overdue_by_priority": [
            {"urgency": k, "overdue": v} for k, v in overdue_by_priority.most_common()
        ],
        "overdue_by_category": [
            {"category": k, "overdue": v} for k, v in overdue_by_category.most_common()
        ],
        "admin_workload": admin_workload,
        "notification_stats": notification_stats,
    }


router = APIRouter(prefix="/analytics", tags=["admin-analytics"])

OPEN_STATUSES = [IssueStatus.new.value, IssueStatus.assigned.value, IssueStatus.in_progress.value, IssueStatus.waiting.value]
TERMINAL_STATUSES = [IssueStatus.resolved.value, IssueStatus.closed.value]


def _iso_date(value) -> str:
    return value.date().isoformat() if isinstance(value, datetime) else value


@router.get("")
async def analytics(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
):
    total = await db.scalar(select(func.count()).select_from(Issue)) or 0

    open_count = await db.scalar(
        select(func.count()).select_from(Issue).where(Issue.status.in_(OPEN_STATUSES))
    ) or 0
    resolved_count = await db.scalar(
        select(func.count()).select_from(Issue).where(Issue.status == IssueStatus.resolved.value)
    ) or 0
    closed_count = await db.scalar(
        select(func.count()).select_from(Issue).where(Issue.status == IssueStatus.closed.value)
    ) or 0

    # Resolution time distribution (hours) over resolved/closed issues.
    now = datetime.now(timezone.utc)
    resolution_hours: list[float] = []
    avg_resolution_hours = None
    if total:
        issues = (
            await db.execute(
                select(Issue.created_at, Issue.resolved_at).where(
                    Issue.status.in_(TERMINAL_STATUSES), Issue.resolved_at.is_not(None)
                )
            )
        ).all()
        for created_at, resolved_at in issues:
            delta = resolved_at - created_at
            resolution_hours.append(delta.total_seconds() / 3600.0)
        if resolution_hours:
            avg_resolution_hours = round(sum(resolution_hours) / len(resolution_hours), 2)

    resolution_rate = round((resolved_count + closed_count) / total, 4) if total else 0.0
    overdue_count = await db.scalar(
        select(func.count())
        .select_from(Issue)
        .where(Issue.status.in_(OPEN_STATUSES), Issue.updated_at < now - timedelta(hours=48))
    ) or 0

    by_status = [
        {"status": s, "count": c}
        for s, c in (await db.execute(select(Issue.status, func.count()).group_by(Issue.status))).all()
    ]
    by_category = [
        {"category": c or "uncategorized", "count": n}
        for c, n in (await db.execute(select(Issue.category, func.count()).group_by(Issue.category))).all()
    ]
    by_urgency = [
        {"urgency": u or "unknown", "count": n}
        for u, n in (await db.execute(select(Issue.urgency, func.count()).group_by(Issue.urgency))).all()
    ]
    by_location = [
        {"location": l or "unknown", "count": n}
        for l, n in (
            await db.execute(
                select(Issue.location, func.count())
                .where(Issue.location.is_not(None))
                .group_by(Issue.location)
                .order_by(func.count().desc())
                .limit(10)
            )
        ).all()
    ]

    # Python-bucketed time series.
    since = now - timedelta(days=29)
    created_rows = (
        await db.execute(select(Issue.created_at).where(Issue.created_at >= since))
    ).scalars()
    daily_counts: Counter[str] = Counter(_iso_date(c) for c in created_rows)
    daily = [
        {"date": (since + timedelta(days=i)).date().isoformat(), "count": daily_counts.get((since + timedelta(days=i)).date().isoformat(), 0)}
        for i in range(30)
    ]

    # Weekly buckets over the last 12 weeks (ISO week key).
    week_since = now - timedelta(weeks=11)
    created_rows_w = (
        await db.execute(select(Issue.created_at).where(Issue.created_at >= week_since))
    ).scalars()
    def _iso_week(dt: datetime) -> str:
        y, w, _ = dt.isocalendar()
        return f"{y}-W{w:02d}"
    weekly_counts: Counter[str] = Counter(_iso_week(c) for c in created_rows_w)
    weekly = []
    anchor = week_since - timedelta(days=week_since.weekday())
    for i in range(12):
        wk = anchor + timedelta(weeks=i)
        weekly.append({"week": _iso_week(wk), "count": weekly_counts.get(_iso_week(wk), 0)})

    # Monthly buckets over the last 12 months.
    month_since = (now - timedelta(days=365)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    created_rows_m = (
        await db.execute(select(Issue.created_at).where(Issue.created_at >= month_since))
    ).scalars()
    def _iso_month(dt: datetime) -> str:
        return dt.strftime("%Y-%m")
    monthly_counts: Counter[str] = Counter(_iso_month(c) for c in created_rows_m)
    monthly = []
    for i in range(12):
        year = month_since.year + ((month_since.month - 1 + i) // 12)
        month = ((month_since.month - 1 + i) % 12) + 1
        monthly.append({"month": f"{year:04d}-{month:02d}", "count": monthly_counts.get(f"{year:04d}-{month:02d}", 0)})

    total_reports = await db.scalar(select(func.count()).select_from(IssueReport)) or 0
    if total:
        multi = (
            await db.execute(
                select(IssueReport.issue_id)
                .group_by(IssueReport.issue_id)
                .having(func.count() > 1)
            )
        ).scalars()
        multi_report_issues = len(list(multi))
    else:
        multi_report_issues = 0

    return {
        "total_issues": total,
        "open_issues": open_count,
        "resolved_issues": resolved_count,
        "closed_issues": closed_count,
        "resolution_rate": resolution_rate,
        "avg_resolution_hours": avg_resolution_hours,
        "overdue_count": overdue_count,
        "by_status": by_status,
        "by_category": by_category,
        "by_urgency": by_urgency,
        "by_location": by_location,
        "over_time": {"daily": daily, "weekly": weekly, "monthly": monthly},
        "duplicates": {
            "total_reports": total_reports,
            "issues_with_multiple_reports": multi_report_issues,
            "average_reports_per_issue": round(total_reports / total, 2) if total else 0,
        },
        "sla": await _compute_sla_analytics(db),
    }