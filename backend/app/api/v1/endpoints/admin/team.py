"""Administrator (team) management - super admin only."""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ROLE_SUPER_ADMIN,
    get_db,
    require_roles,
    require_same_origin,
)
from app.api.v1.endpoints.admin.schemas import (
    AdminOut,
    ResetPasswordRequest,
    TeamCreateRequest,
    TeamUpdateRequest,
)
from app.core.security import hash_password
from app.models import Admin, AdminSession

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/team", tags=["admin-team"])


async def _count_open_issues(db: AsyncSession, admin_id: int) -> int:
    from app.models import Issue, IssueStatus

    return (
        await db.scalar(
            select(func.count())
            .select_from(Issue)
            .where(
                Issue.assignee_id == admin_id,
                Issue.status.in_([IssueStatus.new.value, IssueStatus.assigned.value, IssueStatus.in_progress.value, IssueStatus.waiting.value]),
            )
        )
        or 0
    )


@router.get("")
async def list_team(
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_SUPER_ADMIN)),
):
    rows = (
        await db.execute(select(Admin).order_by(Admin.created_at))
    ).scalars()
    items = []
    for admin in rows:
        out = AdminOut.from_model(admin).model_dump()
        out["open_issue_count"] = await _count_open_issues(db, admin.id)
        items.append(out)
    return {"items": items}


@router.post("", dependencies=[Depends(require_same_origin)])
async def create_team_member(
    body: TeamCreateRequest,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_roles(ROLE_SUPER_ADMIN)),
):
    email = body.email.strip().lower()
    existing = await db.scalar(select(Admin.id).where(Admin.email == email))
    if existing is not None:
        raise HTTPException(status_code=409, detail="an admin with this email already exists")
    admin = Admin(
        email=email,
        name=body.name,
        role=body.role,
        is_active=body.is_active,
        password_hash=hash_password(body.password),
    )
    db.add(admin)
    await db.commit()
    await db.refresh(admin)
    logger.info("Admin %s created by %s", email, _admin.email)
    return AdminOut.from_model(admin)


@router.patch("/{admin_id}", dependencies=[Depends(require_same_origin)])
async def update_team_member(
    admin_id: int,
    body: TeamUpdateRequest,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_roles(ROLE_SUPER_ADMIN)),
):
    admin = await db.get(Admin, admin_id)
    if admin is None:
        raise HTTPException(status_code=404, detail="admin not found")
    updates = body.model_dump(exclude_unset=True)
    if "role" in updates and updates["role"] != admin.role:
        if admin.id == actor.id and updates["role"] != ROLE_SUPER_ADMIN:
            raise HTTPException(status_code=400, detail="you cannot demote your own super admin role")
        if not await _has_other_super_admin(db, admin.id):
            raise HTTPException(status_code=400, detail="cannot remove the last super admin")
    for field, value in updates.items():
        setattr(admin, field, value)
    admin.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(admin)
    return AdminOut.from_model(admin)


async def _has_other_super_admin(db: AsyncSession, exclude_id: int) -> bool:
    return (
        await db.scalar(
            select(func.count())
            .select_from(Admin)
            .where(Admin.role == ROLE_SUPER_ADMIN, Admin.id != exclude_id, Admin.is_active.is_(True))
        )
        or 0
    ) > 0


@router.post("/{admin_id}/deactivate", dependencies=[Depends(require_same_origin)])
async def deactivate(
    admin_id: int,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_roles(ROLE_SUPER_ADMIN)),
):
    admin = await db.get(Admin, admin_id)
    if admin is None:
        raise HTTPException(status_code=404, detail="admin not found")
    if admin.id == actor.id:
        raise HTTPException(status_code=400, detail="you cannot deactivate yourself")
    if admin.role == ROLE_SUPER_ADMIN and not await _has_other_super_admin(db, admin.id):
        raise HTTPException(status_code=400, detail="cannot deactivate the last super admin")
    admin.is_active = False
    admin.updated_at = datetime.now(timezone.utc)
    await db.execute(AdminSession.__table__.delete().where(AdminSession.admin_id == admin.id))
    await db.commit()
    await db.refresh(admin)
    return AdminOut.from_model(admin)


@router.post("/{admin_id}/reactivate", dependencies=[Depends(require_same_origin)])
async def reactivate(
    admin_id: int,
    db: AsyncSession = Depends(get_db),
    _actor=Depends(require_roles(ROLE_SUPER_ADMIN)),
):
    admin = await db.get(Admin, admin_id)
    if admin is None:
        raise HTTPException(status_code=404, detail="admin not found")
    admin.is_active = True
    admin.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(admin)
    return AdminOut.from_model(admin)


@router.post("/{admin_id}/reset-password", dependencies=[Depends(require_same_origin)])
async def reset_password(
    admin_id: int,
    body: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
    _actor=Depends(require_roles(ROLE_SUPER_ADMIN)),
):
    admin = await db.get(Admin, admin_id)
    if admin is None:
        raise HTTPException(status_code=404, detail="admin not found")
    admin.password_hash = hash_password(body.new_password)
    admin.updated_at = datetime.now(timezone.utc)
    await db.execute(AdminSession.__table__.delete().where(AdminSession.admin_id == admin.id))
    await db.commit()
    logger.info("Password reset for admin %s", admin.email)
    return {"ok": True}