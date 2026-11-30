"""M5 admin endpoints: reporter profile, communication timeline, evidence.

All endpoints are behind admin session auth (httpOnly cookie) and backend
role checks. Media is served only to authenticated, authorized admins, never
as a public URL. Outbound admin DMs are queued through the existing outbox so
nothing is sent inside the request.
"""

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_ADMIN, ROLE_VIEWER, get_db, get_settings, require_roles, require_same_origin
from app.models import (
    CommunicationMessage,
    ConversationContext,
    Evidence,
    Issue,
    IssueReport,
    Message,
    Reporter,
)
from app.services import communications as comm_service
from app.services.crh import active_contexts
from app.services.evidence import evidence_file_path, get_storage
from app.services.reporters import get_reporter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/issues", tags=["admin-communications"])
evidence_router = APIRouter(prefix="/evidence", tags=["admin-evidence"])


class ContactReporterRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


def _mask_phone(phone: str | None) -> str | None:
    """Mask a phone for display except the last 4 digits (privacy-friendly)."""
    if not phone:
        return None
    if len(phone) <= 4:
        return phone
    return f"{phone[:-4]}...{phone[-4:]}"


def _reporter_payload(reporter: Reporter | None, phone_masked: bool = True) -> dict | None:
    if reporter is None:
        return None
    return {
        "id": reporter.id,
        "profile_name": reporter.profile_name,
        "whatsapp_jid": reporter.whatsapp_jid,
        "phone_normalized": _mask_phone(reporter.phone_normalized) if phone_masked else reporter.phone_normalized,
        # LID -> real phone resolution (M5.1): `resolved_phone` is the real
        # @c.us number when WAHA resolved it, `phone_is_lid` flags reporters
        # whose identity is a temporary WhatsApp LID (not a dialable number).
        "resolved_phone": _mask_phone(reporter.resolved_phone) if phone_masked else reporter.resolved_phone,
        "resolved_jid": reporter.resolved_jid,
        "phone_is_lid": bool(reporter.whatsapp_jid and reporter.whatsapp_jid.endswith("@lid")),
        "report_count": reporter.report_count,
        "first_seen_at": reporter.first_seen_at.isoformat() if reporter.first_seen_at else None,
        "last_seen_at": reporter.last_seen_at.isoformat() if reporter.last_seen_at else None,
    }


async def issue_reporter(db: AsyncSession, issue: Issue) -> Reporter | None:
    """Find the reporter associated with an issue (its reports first)."""
    report = await db.scalar(
        select(IssueReport)
        .where(
            IssueReport.issue_id == issue.id,
            IssueReport.reporter_db_id.is_not(None),
        )
        .order_by(IssueReport.created_at)
        .limit(1)
    )
    if report is not None and report.reporter_db_id is not None:
        return await get_reporter(db, report.reporter_db_id)
    return None


async def reporter_block(db: AsyncSession, issue: Issue) -> dict | None:
    """Compact reporter block embedded in the issue detail payload."""
    reporter = await issue_reporter(db, issue)
    if reporter is None:
        return None
    active = await active_contexts(db, reporter_id=reporter.id)
    last_contact = await db.scalar(
        select(func.max(CommunicationMessage.created_at)).where(
            CommunicationMessage.reporter_id == reporter.id,
            CommunicationMessage.direction == "outbound",
        )
    )
    return {
        # Admins need the real WhatsApp number on the issue page to follow up
        # manually; the number never appears outside the authenticated dashboard.
        **_reporter_payload(reporter, phone_masked=False),
        "pending_followup": bool(active),
        "last_contacted_at": last_contact.isoformat() if last_contact else None,
    }


async def evidence_block(db: AsyncSession, issue: Issue) -> list[dict]:
    """Evidence attachments for an issue."""
    rows = (
        await db.execute(
            select(Evidence)
            .where(Evidence.issue_id == issue.id)
            .order_by(Evidence.created_at)
        )
    ).scalars()
    result = []
    for evidence in rows:
        reporter = await get_reporter(db, evidence.reporter_id) if evidence.reporter_id else None
        result.append(
            {
                "id": evidence.id,
                "provider": evidence.provider,
                "provider_message_id": evidence.provider_message_id,
                "source": evidence.source,
                "mime_type": evidence.mime_type,
                "file_size": evidence.file_size,
                "filename": evidence.filename,
                "message_id": evidence.message_id,
                "reporter_name": reporter.profile_name if reporter else None,
                "created_at": evidence.created_at.isoformat() if evidence.created_at else None,
            }
        )
    return result


async def communication_block(
    db: AsyncSession, issue: Issue, window_minutes: int = 10
) -> list[dict]:
    """Communication timeline for an issue (M6 reporter-conversation view).

    Defaults to the last ``window_minutes`` of activity so the reporter
    conversation opens focused; pass ``window_minutes=0`` to return the full
    history (shown only when the admin asks for it).
    """
    query = select(CommunicationMessage).where(
        or_(
            CommunicationMessage.issue_id == issue.id,
            CommunicationMessage.reporter_id.in_(
                select(IssueReport.reporter_db_id).where(
                    IssueReport.issue_id == issue.id,
                    IssueReport.reporter_db_id.is_not(None),
                )
            ),
        )
    )
    if window_minutes and window_minutes > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
        query = query.where(CommunicationMessage.created_at >= cutoff)
    rows = (await db.execute(query.order_by(CommunicationMessage.created_at))).scalars()
    return [
        {
            "id": row.id,
            "direction": row.direction,
            "kind": row.kind,
            "text": row.text,
            "channel_id": row.channel_id,
            "channel_type": row.channel_type,
            "provider": row.provider,
            "provider_message_id": row.provider_message_id,
            "message_id": row.message_id,
            "outbound_id": row.outbound_id,
            "admin_id": row.admin_id,
            "status": row.status,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@router.get("/{issue_id}/reporter")
async def get_issue_reporter(
    issue_id: int,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
):
    """Reporter profile: contact, report count, related issues, pending Qs."""
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    reporter = await issue_reporter(db, issue)
    if reporter is None:
        return {"reporter": None}
    related_rows = (
        await db.execute(
            select(Issue, func.count(IssueReport.id))
            .join(IssueReport, IssueReport.issue_id == Issue.id)
            .where(IssueReport.reporter_db_id == reporter.id)
            .group_by(Issue.id)
            .order_by(Issue.created_at.desc())
        )
    ).all()
    related = [
        {
            "id": issue.id,
            "ref_id": issue.ref_id,
            "title": issue.title,
            "status": issue.status,
            "urgency": issue.urgency,
            "report_count": count,
            "created_at": issue.created_at.isoformat() if issue.created_at else None,
        }
        for issue, count in related_rows
    ]
    active = await active_contexts(db, reporter_id=reporter.id)
    recent_comm = (
        await db.execute(
            select(CommunicationMessage)
            .where(
                CommunicationMessage.reporter_id == reporter.id,
                CommunicationMessage.kind.in_(
                    ["admin_dm", "followup", "reply", "acknowledgement", "resolution", "note"]
                ),
            )
            .order_by(CommunicationMessage.created_at.desc())
            .limit(20)
        )
    ).scalars()
    return {
        "reporter": _reporter_payload(reporter, phone_masked=False),
        "related_issues": related,
        "total_reports": reporter.report_count,
        "pending_followup": bool(active),
        "reply_pending": bool(active),
        "last_contacted_at": None,
        "recent_messages": [
            {
                "id": row.id,
                "direction": row.direction,
                "kind": row.kind,
                "text": row.text,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in recent_comm
        ],
    }


@router.get("/{issue_id}/communication")
async def get_issue_communication(
    issue_id: int,
    window_minutes: int = Query(default=10, ge=0, description="Recent window in minutes; 0 = full history"),
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    return {"items": await communication_block(db, issue, window_minutes=window_minutes)}


@router.post("/{issue_id}/contact", dependencies=[Depends(require_same_origin)])
async def contact_reporter(
    issue_id: int,
    body: ContactReporterRequest,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_roles(ROLE_ADMIN)),
    settings=Depends(get_settings),
):
    """Queue an admin-initiated personal WhatsApp message to the reporter."""
    if not settings.whatsapp_admin_dm_enabled:
        raise HTTPException(status_code=409, detail="admin WhatsApp DMs are disabled")
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    reporter = await issue_reporter(db, issue)
    if reporter is None:
        raise HTTPException(status_code=400, detail="no reporter is linked to this issue")
    outbound = await comm_service.enqueue_admin_dm(
        db, issue=issue, reporter=reporter, admin=admin, text=body.text, settings=settings
    )
    if outbound is None:
        raise HTTPException(status_code=409, detail="duplicate or suppressed message")
    await db.commit()
    await db.refresh(issue)
    return {
        "outbound_id": outbound.id,
        "status": outbound.status,
        "channel_id": outbound.channel_id,
    }


@router.get("/{issue_id}/evidence")
async def get_issue_evidence(
    issue_id: int,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
):
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="issue not found")
    return {"items": await evidence_block(db, issue)}


@evidence_router.get("/{evidence_id}/download")
async def download_evidence(
    evidence_id: int,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_VIEWER)),
    settings=Depends(get_settings),
):
    """Stream an evidence file to an authenticated admin (never public)."""
    evidence = await db.get(Evidence, evidence_id)
    if evidence is None:
        raise HTTPException(status_code=404, detail="evidence not found")
    storage = get_storage(settings)
    try:
        path = evidence_file_path(storage, evidence.storage_ref)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid evidence reference") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="evidence file missing on storage")
    return FileResponse(
        path,
        media_type=evidence.mime_type or "application/octet-stream",
        filename=evidence.filename,
    )
