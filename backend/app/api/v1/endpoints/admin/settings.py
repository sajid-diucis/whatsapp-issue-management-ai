"""Safe, read-only dashboard settings + admin preferences.

Only non-secret configuration is exposed: system info, notification toggles,
and the configured option lists. API keys, tokens, and database credentials
are never returned.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_VIEWER, get_db, get_settings, require_roles
from app.models import Issue, IssueStatus, MessageExtraction

router = APIRouter(prefix="/settings", tags=["admin-settings"])


@router.get("")
async def settings(
    _admin=Depends(require_roles(ROLE_VIEWER)),
    db: AsyncSession = Depends(get_db),
    settings=Depends(get_settings),
):
    issue_cats = set(
        (await db.execute(select(Issue.category).where(Issue.category.is_not(None)))).scalars()
    )
    extraction_cats = set(
        (await db.execute(select(MessageExtraction.category).where(MessageExtraction.category.is_not(None)))).scalars()
    )
    categories = sorted(c for c in (issue_cats | extraction_cats) if c)
    locations = sorted(
        loc
        for loc in (await db.execute(select(Issue.location).where(Issue.location.is_not(None)))).scalars()
        if loc
    )
    return {
        "system": {
            "app_name": settings.app_name,
            "app_env": settings.app_env,
            "status_options": [s.value for s in IssueStatus],
            "urgency_options": ["low", "medium", "high", "critical", "unknown"],
            "categories": categories,
            "locations": locations,
            "session_max_hours": settings.admin_session_max_hours,
        },
        "notifications": {
            "whatsapp_ack_enabled": settings.whatsapp_ack_enabled,
            "whatsapp_resolution_notify_enabled": settings.whatsapp_resolution_notify_enabled,
            "ack_confidence_threshold": settings.ack_confidence_threshold,
        },
        "reporter_communication": {
            "whatsapp_admin_dm_enabled": settings.whatsapp_admin_dm_enabled,
            "whatsapp_auto_followup_enabled": settings.whatsapp_auto_followup_enabled,
            "followup_max_per_issue": settings.reporter_followup_max_per_issue,
            "followup_cooldown_minutes": settings.reporter_followup_cooldown_minutes,
            "conversation_expiry_hours": settings.conversation_expiry_hours,
        },
    }