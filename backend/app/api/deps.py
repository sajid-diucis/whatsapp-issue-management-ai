"""Shared FastAPI dependencies.

Exports the database session + settings dependencies and the admin dashboard
authentication/authorization guards. Permissions are enforced here, server
side - never trust the frontend.
"""

import logging
from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings, Settings
from app.core.database import get_db
from app.core.security import hash_token
from app.models import Admin, AdminSession

logger = logging.getLogger(__name__)

ROLE_SUPER_ADMIN = "super_admin"
ROLE_ADMIN = "admin"
ROLE_VIEWER = "viewer"

__all__ = [
    "get_db",
    "get_settings",
    "get_current_admin",
    "require_roles",
    "require_same_origin",
    "ROLE_SUPER_ADMIN",
    "ROLE_ADMIN",
    "ROLE_VIEWER",
]


async def get_current_admin(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Admin:
    """Resolve the authenticated admin from the httpOnly session cookie."""
    token = request.cookies.get(settings.admin_session_cookie)
    if not token:
        raise HTTPException(status_code=401, detail="not authenticated")
    session = await db.scalar(
        select(AdminSession).where(AdminSession.token_hash == hash_token(token))
    )
    if session is None:
        raise HTTPException(status_code=401, detail="invalid session")
    now = datetime.now(timezone.utc)
    # SQLite returns naive UTC datetimes; Postgres returns tz-aware. Normalize
    # so the expiry check works on both backends.
    expires = session.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= now:
        raise HTTPException(status_code=401, detail="session expired")
    admin = await db.get(Admin, session.admin_id)
    if admin is None or not admin.is_active:
        raise HTTPException(status_code=401, detail="account disabled")
    session.last_used_at = now
    await db.flush()
    return admin


# Role hierarchy: super_admin >= admin >= viewer. Dependencies ask for the
# *minimum* level required, so an admin (or super admin) can call any route
# marked viewer-level, and only super admins can call super_admin routes.
ROLE_LEVELS: dict[str, int] = {
    ROLE_VIEWER: 1,
    ROLE_ADMIN: 2,
    ROLE_SUPER_ADMIN: 3,
}


def require_roles(*roles: str):
    """Dependency factory requiring the admin to meet at least one of ``roles``.

    ``roles`` name the minimum acceptable role; the hierarchy above decides
    who qualifies. ``require_roles(ROLE_ADMIN)`` therefore allows admin and
    super_admin, and ``require_roles(ROLE_SUPER_ADMIN)`` allows super_admin only.
    """

    required_level = min(ROLE_LEVELS.get(role, 0) for role in roles)

    async def _guard(admin: Annotated[Admin, Depends(get_current_admin)]) -> Admin:
        if ROLE_LEVELS.get(admin.role, 0) < required_level:
            raise HTTPException(status_code=403, detail="insufficient permissions")
        return admin

    return _guard


async def require_same_origin(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> None:
    """Reject state-changing admin requests that cannot carry the session cookie.

    The httpOnly session cookie is SameSite=Lax, which is the primary CSRF
    defense: browsers never attach a Lax cookie to a cross-site POST, so any
    state-changing request carrying the cookie is same-site by construction.
    Codespaces/VS Code web previews present many valid origins (the forwarded
    port URL, `null` from a sandboxed preview pane, github.dev hosts), so
    when the session cookie is present the request is accepted regardless of
    Origin.

    Requests WITHOUT the session cookie get extra defense in depth here: only
    allowlisted or same-origin requests pass, and `null` origins are always
    rejected (there is no legitimate cookie-less request that mutates state).
    """
    origin = request.headers.get("origin")
    if not origin:
        return
    if request.cookies.get(settings.admin_session_cookie):
        return
    if origin == "null":
        raise HTTPException(status_code=403, detail="cross-origin request rejected")
    allowed = set(settings.admin_cors_origin_list)
    scheme = request.url.scheme
    host = request.headers.get("host", "")
    if origin in allowed or origin == f"{scheme}://{host}":
        return
    raise HTTPException(status_code=403, detail="cross-origin request rejected")
