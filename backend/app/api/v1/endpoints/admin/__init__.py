"""Admin dashboard API routers (auth, issues, team, analytics, settings)."""

from fastapi import APIRouter

from app.api.v1.endpoints.admin import (
    analytics,
    auth,
    communication,
    dashboard,
    followups,
    issues,
    notifications,
    settings as settings_router,
    sla,
    team,
)

admin_router = APIRouter(prefix="/admin")
admin_router.include_router(auth.router)
admin_router.include_router(dashboard.router)
admin_router.include_router(issues.router)
admin_router.include_router(team.router)
admin_router.include_router(analytics.router)
admin_router.include_router(settings_router.router)
admin_router.include_router(sla.router)
admin_router.include_router(followups.router)
admin_router.include_router(notifications.router)
admin_router.include_router(communication.router)
admin_router.include_router(communication.evidence_router)