"""Shared helpers for admin dashboard tests (hermetic, SQLite-safe)."""

import uuid

from app.core.security import hash_password
from app.models import Admin, Issue

ADMIN_PASSWORD = "TestPassword123!"


async def create_admin(db_factory, email, password=ADMIN_PASSWORD, role="super_admin", name=None, is_active=True):
    """Create an admin directly in the test DB and return the ORM object."""
    email = email.strip().lower()
    admin = Admin(
        email=email,
        name=name or email.split("@")[0],
        role=role,
        is_active=is_active,
        password_hash=hash_password(password),
    )
    async with db_factory() as session:
        session.add(admin)
        await session.commit()
        await session.refresh(admin)
        return admin


DEFAULT_SLA_POLICIES = [
    # urgency, response, resolution, first_reminder, first_escalation, repeat_escalation
    ("critical", 15, 240, 15, 30, 30),
    ("high", 60, 480, 60, 120, 120),
    ("medium", 360, 2880, 360, 720, 720),
    ("low", 1440, 10080, 1440, 2880, 1440),
    ("unknown", 360, 2880, 360, 720, 720),
]


async def seed_sla_policies(db_factory):
    """Seed the 5 default SLA policies (mirrors the 0006 migration seed)."""
    from app.models import SlaPolicy

    async with db_factory() as session:
        for urgency, resp, reso, remind, esc, repeat in DEFAULT_SLA_POLICIES:
            session.add(
                SlaPolicy(
                    urgency=urgency,
                    response_minutes=resp,
                    resolution_minutes=reso,
                    first_reminder_minutes=remind,
                    first_escalation_minutes=esc,
                    repeat_escalation_minutes=repeat,
                    enabled=True,
                )
            )
        await session.commit()


async def create_issue(db_factory, ref_id=None, title="Test issue", description="A test problem",
                       category="infrastructure", location=None, urgency="medium", status="new", **kwargs):
    if ref_id is None:
        ref_id = f"ISS-TEST-{uuid.uuid4().hex[:8].upper()}"
    """Create an issue directly in the test DB and return the ORM object."""
    issue = Issue(
        ref_id=ref_id,
        title=title,
        description=description,
        category=category,
        location=location,
        urgency=urgency,
        status=status,
        **kwargs,
    )
    async with db_factory() as session:
        session.add(issue)
        await session.commit()
        await session.refresh(issue)
        return issue


import asyncio


def run_async(coro):
    """Run an async helper from a sync test (TestClient runs its own loop)."""
    return asyncio.run(coro)
