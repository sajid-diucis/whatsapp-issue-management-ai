"""Admin authentication: login, logout, session, password change."""

import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_VIEWER, get_current_admin, get_db, get_settings, require_roles
from app.api.v1.endpoints.admin.schemas import AdminOut, ChangePasswordRequest, LoginRequest
from app.core.rate_limit import login_allowed, record_failed_login, reset_failed_logins
from app.core.security import generate_session_token, hash_password, hash_token, verify_password
from app.models import Admin, AdminSession

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["admin-auth"])


def _set_session_cookie(response: Response, settings, token: str, max_age: int) -> None:
    response.set_cookie(
        key=settings.admin_session_cookie,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
        path="/",
    )


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/login", response_model=AdminOut)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings=Depends(get_settings),
):
    """Authenticate an admin and set an httpOnly session cookie.

    Failed attempts are rate-limited per client IP; the session cookie never
    carries secrets beyond the opaque random token.
    """
    key = _client_key(request)
    if not login_allowed(key):
        raise HTTPException(status_code=429, detail="too many login attempts, try later")
    email = body.email.strip().lower()
    admin = await db.scalar(select(Admin).where(Admin.email == email))
    if admin is None or not verify_password(body.password, admin.password_hash):
        record_failed_login(key)
        raise HTTPException(status_code=401, detail="invalid email or password")
    if not admin.is_active:
        record_failed_login(key)
        raise HTTPException(status_code=403, detail="account is disabled")
    reset_failed_logins(key)
    admin.last_login_at = datetime.now(timezone.utc)
    token = generate_session_token()
    max_age = int(settings.admin_session_max_hours * 3600)
    db.add(
        AdminSession(
            admin_id=admin.id,
            token_hash=hash_token(token),
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=max_age),
        )
    )
    await db.commit()
    _set_session_cookie(response, settings, token, max_age)
    logger.info("Admin %s logged in", admin.email)
    return AdminOut.from_model(admin)


@router.get("/guest-status")
async def guest_status(settings=Depends(get_settings)):
    """Whether guest (read-only viewer) login is enabled.

    Public on purpose: it only reveals a configuration flag so the login page
    can hide the demo guest button when disabled. No session is created here.
    """
    return {"enabled": settings.guest_login_enabled, "email": settings.guest_login_email}


@router.post("/guest-login")
async def guest_login(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings=Depends(get_settings),
):
    """Issue a read-only viewer session for the configured guest account.

    Demo convenience: gated by ``guest_login_enabled`` (default off). It does
    NOT take a password - the flag alone grants a viewer (read-only) session,
    so it must stay disabled outside throwaway/demo deployments. The guest
    account is created as role=viewer on first use with an unguessable random
    password hash (password login stays impossible). Never grant anything
    above viewer through this endpoint.
    """
    if not settings.guest_login_enabled:
        raise HTTPException(status_code=403, detail="guest login is not enabled")
    key = _client_key(request)
    if not login_allowed(key):
        raise HTTPException(status_code=429, detail="too many login attempts, try later")

    email = settings.guest_login_email.strip().lower()
    admin = await db.scalar(select(Admin).where(Admin.email == email))
    if admin is None:
        admin = Admin(
            email=email,
            name="Guest (read-only)",
            role=ROLE_VIEWER,
            is_active=True,
            password_hash=hash_password(secrets.token_urlsafe(32)),
        )
        db.add(admin)
        await db.flush()
    elif admin.role != ROLE_VIEWER or not admin.is_active:
        raise HTTPException(status_code=403, detail="guest account unavailable")

    reset_failed_logins(key)
    admin.last_login_at = datetime.now(timezone.utc)
    token = generate_session_token()
    max_age = int(settings.admin_session_max_hours * 3600)
    db.add(
        AdminSession(
            admin_id=admin.id,
            token_hash=hash_token(token),
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=max_age),
        )
    )
    await db.commit()
    _set_session_cookie(response, settings, token, max_age)
    logger.info("Guest (viewer) login for %s", admin.email)
    return AdminOut.from_model(admin)


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings=Depends(get_settings),
):
    """End the current session and clear the cookie."""
    token = request.cookies.get(settings.admin_session_cookie)
    if token:
        session = await db.scalar(
            select(AdminSession).where(AdminSession.token_hash == hash_token(token))
        )
        if session is not None:
            await db.delete(session)
            await db.commit()
    response.delete_cookie(settings.admin_session_cookie, path="/")
    return {"ok": True}


@router.get("/me", response_model=AdminOut)
async def me(admin: Admin = Depends(get_current_admin)):
    return AdminOut.from_model(admin)


@router.post("/change-password", response_model=AdminOut)
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    admin: Admin = Depends(require_roles(ROLE_VIEWER)),
    db: AsyncSession = Depends(get_db),
    settings=Depends(get_settings),
):
    """Change the authenticated admin's password; other sessions are revoked."""
    if not verify_password(body.current_password, admin.password_hash):
        raise HTTPException(status_code=400, detail="current password is incorrect")
    admin.password_hash = hash_password(body.new_password)
    admin.updated_at = datetime.now(timezone.utc)
    # Revoke every other session (keep the current one).
    await db.execute(
        AdminSession.__table__.delete().where(
            AdminSession.admin_id == admin.id,
            AdminSession.token_hash != hash_token(request.cookies.get(settings.admin_session_cookie) or ""),
        )
    )
    await db.commit()
    logger.info("Admin %s changed password", admin.email)
    return AdminOut.from_model(admin)