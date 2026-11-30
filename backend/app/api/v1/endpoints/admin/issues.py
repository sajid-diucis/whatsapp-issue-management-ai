"""Admin issue management: list, detail, assignment, lifecycle, comments."""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_ADMIN, ROLE_VIEWER, get_db, get_settings, require_roles, require_same_origin
from app.api.v1.endpoints.admin.schemas import (
    AdminOut,
    AssignRequest,
    CommentCreateRequest,
    IssueUpdateRequest,
    ReopenRequest,
    ResolveRequest,
    StatusRequest,
)
from app.models import (
    Admin,
    FollowupEvent,
    Issue,
    IssueActivity,
    IssueComment,
    IssueReport,
    IssueSla,
    IssueStatus,
    IssueStatusEvent,
    Message,
    MessageExtraction,
    SlaPolicy,
)
from app.services import lifecycle
from app.api.v1.endpoints.admin.communication import communication_block, evidence_block, reporter_block

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/issues", tags=["admin-issues"])

URGENCY_VALUES = {"low", "medium", "high", "critical", "unknown"}
SORTS = {"created_at", "updated_at", "status", "title"}


async def _admin_out(db: AsyncSession, admin_id: int | None) -> AdminOut | None:
    if admin_id is None:
        return None
    admin = await db.get(Admin, admin_id)
    return AdminOut.from_model(admin) if admin else None


async def _issue_payload(db: AsyncSession, issue: Issue, include_detail: bool = False) -> dict:
    report_count = (
        await db.scalar(
            select(func.count()).select_from(IssueReport).where(IssueReport.issue_id == issue.id)
        )
        or 0
    )
    payload = {
        "id": issue.id,
        "ref_id": issue.ref_id,
        "title": issue.title,
        "description": issue.description,
        "category": issue.category,
        "location": issue.location,
        "urgency": issue.urgency,
        "status": issue.status,
        "assignee": await _admin_out(db, issue.assignee_id),
        "assigned_at": issue.assigned_at.isoformat() if issue.assigned_at else None,
        "resolved_at": issue.resolved_at.isoformat() if issue.resolved_at else None,
        "report_count": report_count,
        "source_message_id": issue.source_message_id,
        "created_at": issue.created_at.isoformat() if issue.created_at else None,
        "updated_at": issue.updated_at.isoformat() if issue.updated_at else None,
        "detail": None,
    }
    if include_detail:
        payload["detail"] = await _issue_detail(db, issue)
    return payload


async def _issue_detail(db: AsyncSession, issue: Issue) -> dict:
    # Linked reports with their message + extraction info.
    reports = []
    rows = (
        await db.execute(
            select(IssueReport, Message, MessageExtraction)
            .join(Message, Message.id == IssueReport.message_id)
            .outerjoin(MessageExtraction, MessageExtraction.message_id == Message.id)
            .where(IssueReport.issue_id == issue.id)
            .order_by(IssueReport.created_at)
        )
    ).all()
    for report, message, extraction in rows:
        reports.append(
            {
                "id": report.id,
                "message_id": message.id,
                "text": message.text,
                "sender_id": message.sender_id,
                "channel_id": message.channel_id,
                "channel_type": message.channel_type,
                "reporter_id": report.reporter_id,
                "is_source": message.id == issue.source_message_id,
                "received_at": message.received_at.isoformat() if message.received_at else None,
                "intent": extraction.intent if extraction else None,
                "confidence": extraction.confidence if extraction else None,
                "language": extraction.language if extraction else None,
            }
        )
    # Internal comments.
    comments = []
    comment_rows = (
        await db.execute(
            select(IssueComment).where(IssueComment.issue_id == issue.id).order_by(IssueComment.created_at)
        )
    ).scalars()
    for comment in comment_rows:
        comments.append(
            {
                "id": comment.id,
                "body": comment.body,
                "author_name": comment.author_name,
                "author_id": comment.admin_id,
                "created_at": comment.created_at.isoformat() if comment.created_at else None,
            }
        )
    # Activity timeline.
    timeline = []
    activity_rows = (
        await db.execute(
            select(IssueActivity).where(IssueActivity.issue_id == issue.id).order_by(IssueActivity.created_at)
        )
    ).scalars()
    for activity in activity_rows:
        timeline.append(
            {
                "id": activity.id,
                "kind": activity.kind,
                "message": activity.message,
                "actor_type": activity.actor_type,
                "actor_name": activity.actor_name,
                "detail": activity.detail,
                "created_at": activity.created_at.isoformat() if activity.created_at else None,
            }
        )
    # M5 reporter / evidence / communication blocks (authorized admins).
    reporter = await reporter_block(db, issue)
    evidence = await evidence_block(db, issue)
    communication = await communication_block(db, issue)

    # M4 SLA status block (computed from stored timestamps).
    sla_info: dict | None = None
    sla = await db.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
    if sla is not None:
        from app.services import sla as sla_service

        settings = get_settings()
        policies = {
            p.urgency: p for p in (await db.execute(select(SlaPolicy))).scalars()
        }
        state = sla_service.determine_state(
            now=datetime.now(timezone.utc),
            issue=issue,
            sla=sla,
            response_deadline=sla_service.as_utc(sla.response_deadline),
            resolution_deadline=sla_service.as_utc(sla.resolution_deadline),
            pause_escalation_on_waiting=settings.sla_pause_escalation_on_waiting,
            continue_resolution_on_waiting=settings.sla_continue_resolution_on_waiting,
        )
        events_count = (
            await db.scalar(
                select(func.count())
                .select_from(FollowupEvent)
                .where(FollowupEvent.issue_id == issue.id)
            )
            or 0
        )
        sla_info = {
            "state": state,
            "first_response_at": sla.first_response_at.isoformat() if sla.first_response_at else None,
            "response_deadline": sla.response_deadline.isoformat() if sla.response_deadline else None,
            "resolution_deadline": sla.resolution_deadline.isoformat() if sla.resolution_deadline else None,
            "escalation_level": sla.escalation_level,
            "escalated_at": sla.escalated_at.isoformat() if sla.escalated_at else None,
            "waiting_started_at": sla.waiting_started_at.isoformat() if sla.waiting_started_at else None,
            "waiting_reason": sla.waiting_reason,
            "resolution_cycle": sla.resolution_cycle,
            "followup_event_count": events_count,
        }
    return {
        "reports": reports,
        "comments": comments,
        "timeline": timeline,
        "sla": sla_info,
        "reporter": reporter,
        "evidence": evidence,
        "communication": communication,
    }


@router.get("")
async def list_issues(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
    search: str | None = Query(default=None, max_length=200),
    status: str | None = Query(default=None),
    urgency: str | None = Query(default=None),
    category: str | None = Query(default=None, max_length=100),
    location: str | None = Query(default=None, max_length=255),
    assignee_id: int | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    sort: str = Query(default="updated_at"),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
    stmt = select(Issue)
    if search:
        like = f"%{search}%"
        stmt = stmt.where(
            or_(
                Issue.title.ilike(like),
                Issue.description.ilike(like),
                Issue.ref_id.ilike(like),
            )
        )
    if status:
        stmt = stmt.where(Issue.status == status)
    if urgency:
        stmt = stmt.where(Issue.urgency == urgency)
    if category:
        stmt = stmt.where(Issue.category == category)
    if location:
        stmt = stmt.where(Issue.location.ilike(f"%{location}%"))
    if assignee_id is not None:
        stmt = stmt.where(Issue.assignee_id == assignee_id)
    if date_from:
        stmt = stmt.where(Issue.created_at >= date_from)
    if date_to:
        stmt = stmt.where(Issue.created_at <= date_to)

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    if sort in SORTS:
        col = getattr(Issue, sort)
        stmt = stmt.order_by(col.asc() if order == "asc" else col.desc())
    items = (
        (await db.execute(stmt.offset((page - 1) * page_size).limit(page_size))).scalars().all()
    )
    return {
        "items": [await _issue_payload(db, i) for i in items],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
    }


@router.get("/{issue_id}")
async def get_issue(
    issue_id: int,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    return await _issue_payload(db, issue, include_detail=True)


@router.patch("/{issue_id}", dependencies=[Depends(require_same_origin)])
async def update_issue(
    issue_id: int,
    body: IssueUpdateRequest,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_ADMIN)),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    updates = body.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(issue, field, value)
    issue.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(issue)
    return await _issue_payload(db, issue)


@router.post("/{issue_id}/assign", dependencies=[Depends(require_same_origin)])
async def assign(
    issue_id: int,
    body: AssignRequest,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_ADMIN)),
    settings=Depends(get_settings),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    if body.assignee_id is None:
        await lifecycle.unassign_issue(db, issue=issue, admin=admin)
    else:
        assignee = await db.get(Admin, body.assignee_id)
        if assignee is None or not assignee.is_active:
            raise HTTPException(status_code=400, detail="assignee not found or inactive")
        await lifecycle.assign_issue(db, issue=issue, assignee=assignee, admin=admin, settings=settings)
    await db.commit()
    await db.refresh(issue)
    return await _issue_payload(db, issue)


@router.post("/{issue_id}/status", dependencies=[Depends(require_same_origin)])
async def change_status(
    issue_id: int,
    body: StatusRequest,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_ADMIN)),
    settings=Depends(get_settings),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    try:
        await lifecycle.change_status(db, issue=issue, to_status=body.status, admin=admin, note=body.note, settings=settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(issue)
    return await _issue_payload(db, issue)


@router.post("/{issue_id}/resolve", dependencies=[Depends(require_same_origin)])
async def resolve(
    issue_id: int,
    body: ResolveRequest | None = None,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_ADMIN)),
    settings=Depends(get_settings),
):
    """Resolve an issue (explicit admin confirmation) and notify via WhatsApp."""
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    try:
        await lifecycle.resolve_issue(
            db, issue=issue, admin=admin, note=body.note if body else None, settings=settings
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(issue)
    return await _issue_payload(db, issue)


@router.post("/{issue_id}/reopen", dependencies=[Depends(require_same_origin)])
async def reopen(
    issue_id: int,
    body: ReopenRequest | None = None,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_ADMIN)),
    settings=Depends(get_settings),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    try:
        await lifecycle.reopen_issue(db, issue=issue, admin=admin, note=body.note if body else None, settings=settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(issue)
    return await _issue_payload(db, issue)


@router.get("/{issue_id}/comments")
async def list_comments(
    issue_id: int,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    rows = (
        await db.execute(
            select(IssueComment).where(IssueComment.issue_id == issue_id).order_by(IssueComment.created_at)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": c.id,
                "body": c.body,
                "author_name": c.author_name,
                "author_id": c.admin_id,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in rows
        ]
    }


@router.post("/{issue_id}/comments", dependencies=[Depends(require_same_origin)])
async def add_comment(
    issue_id: int,
    body: CommentCreateRequest,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_ADMIN)),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    comment = await lifecycle.add_comment(db, issue=issue, admin=admin, body=body.body)
    await db.commit()
    return {
        "id": comment.id,
        "body": comment.body,
        "author_name": comment.author_name,
        "author_id": comment.admin_id,
        "created_at": comment.created_at.isoformat() if comment.created_at else None,
    }