"""M4 SLA lifecycle integration tests: creation, assignment, resolution, waiting, reopen."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from admin_helpers import create_admin, create_issue, seed_sla_policies
from app.core.config import get_settings
from app.models import Admin, Issue, IssueSla, ResolutionCycle
from app.services import followups, lifecycle


async def _fresh_issue(session, issue_id):
    return await session.get(Issue, issue_id)


async def test_issue_creation_initializes_sla(db_session_factory):
    settings = get_settings()
    issue = await create_issue(db_session_factory, urgency="high", status="new")
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        sla = await followups.ensure_issue_sla(session, issue=fresh, settings=settings)
        await session.commit()
    async with db_session_factory() as session:
        sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
        assert sla is not None
        from app.services import sla as sla_service

        assert sla.response_deadline is not None
        assert sla.resolution_deadline is not None
        assert sla.resolution_cycle == 0
        # High urgency: response 60m (normalize naive SQLite timestamps).
        assert sla_service.as_utc(sla.response_deadline) <= datetime.now(timezone.utc) + timedelta(minutes=61)
        # SLA_STARTED activity recorded.
        from app.models import IssueActivity

        acts = (
            await session.execute(
                select(IssueActivity).where(IssueActivity.issue_id == issue.id)
            )
        ).scalars().all()
        assert any(a.kind == "sla_started" for a in acts)


async def test_assign_fulfills_response_sla(db_session_factory):
    settings = get_settings()
    admin = await create_admin(db_session_factory, "assigner@example.com", role="admin")
    assignee = await create_admin(db_session_factory, "assignee@example.com", role="admin")
    issue = await create_issue(db_session_factory, urgency="medium", status="new")
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a1 = await session.get(Admin, admin.id)
        a2 = await session.get(Admin, assignee.id)
        await lifecycle.assign_issue(session, issue=fresh, assignee=a2, admin=a1, settings=settings)
        await session.commit()
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        assert fresh.status == "assigned"
        sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
        assert sla is not None
        assert sla.first_response_at is not None  # assignment is a qualifying response


async def test_in_progress_fulfills_response_sla(db_session_factory):
    settings = get_settings()
    admin = await create_admin(db_session_factory, "admin@example.com", role="admin")
    issue = await create_issue(db_session_factory, urgency="medium", status="new")
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.change_status(session, issue=fresh, to_status="in_progress", admin=a, settings=settings)
        await session.commit()
    async with db_session_factory() as session:
        sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
        assert sla.first_response_at is not None


async def test_resolve_records_cycle_and_cancels_followups(db_session_factory):
    settings = get_settings()
    admin = await create_admin(db_session_factory, "admin@example.com", role="admin")
    issue = await create_issue(db_session_factory, urgency="medium", status="assigned")
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        # Schedule a follow-up event first, then resolve -> it must be cancelled.
        from app.models import FollowupEvent
        session.add(FollowupEvent(issue_id=issue.id, rule_id="assignment_reminder",
                                  event_type="ASSIGNMENT_REMINDER", level=0, status="scheduled",
                                  idempotency_key=f"{issue.id}:assignment_reminder:0:test"))
        await session.flush()
        await lifecycle.resolve_issue(session, issue=fresh, admin=a, settings=settings, notify=False)
        await session.commit()
    async with db_session_factory() as session:
        cycles = (
            await session.execute(
                select(ResolutionCycle).where(ResolutionCycle.issue_id == issue.id)
            )
        ).scalars().all()
        assert len(cycles) == 1
        assert cycles[0].cycle_number == 0
        assert cycles[0].resolved_at is not None
        assert cycles[0].resolution_duration_seconds is not None and cycles[0].resolution_duration_seconds >= 0
        events = (
            await session.execute(
                select(FollowupEvent).where(FollowupEvent.issue_id == issue.id)
            )
        ).scalars().all()
        scheduled = [e for e in events if e.rule_id == "assignment_reminder"]
        assert scheduled and scheduled[0].status == "cancelled"
        fresh = await _fresh_issue(session, issue.id)
        assert fresh.status == "resolved"


async def test_waiting_and_resume(db_session_factory):
    settings = get_settings()
    admin = await create_admin(db_session_factory, "admin@example.com", role="admin")
    issue = await create_issue(db_session_factory, urgency="medium", status="assigned")
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.change_status(session, issue=fresh, to_status="waiting", admin=a,
                                      note="waiting for vendor", settings=settings)
        await session.commit()
    async with db_session_factory() as session:
        sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
        assert sla.waiting_started_at is not None
        assert sla.waiting_reason == "waiting for vendor"
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.change_status(session, issue=fresh, to_status="in_progress", admin=a, settings=settings)
        await session.commit()
    async with db_session_factory() as session:
        sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
        assert sla.waiting_started_at is None
        assert sla.first_response_at is not None  # IN_PROGRESS also records a response


async def test_reopen_starts_new_cycle_and_preserves_previous(db_session_factory):
    settings = get_settings()
    admin = await create_admin(db_session_factory, "admin@example.com", role="admin")
    issue = await create_issue(db_session_factory, urgency="medium", status="assigned")
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.resolve_issue(session, issue=fresh, admin=a, settings=settings, notify=False)
        await session.commit()
    resolved_issue = None
    async with db_session_factory() as session:
        resolved_issue = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.reopen_issue(session, issue=resolved_issue, admin=a, settings=settings)
        await session.commit()
    async with db_session_factory() as session:
        cycles = (
            await session.execute(
                select(ResolutionCycle).where(ResolutionCycle.issue_id == issue.id).order_by(ResolutionCycle.cycle_number)
            )
        ).scalars().all()
        assert len(cycles) == 2
        assert cycles[0].cycle_number == 0
        assert cycles[0].resolved_at is not None
        assert cycles[0].reopened_at is not None  # previous cycle preserved
        assert cycles[1].cycle_number == 1
        assert cycles[1].started_at is not None
        assert cycles[1].resolved_at is None  # new cycle open
        sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
        assert sla.resolution_cycle == 1
        assert sla.escalation_level == 0  # reset on reopen
        assert sla.resolution_deadline is not None  # refreshed for the new cycle
        fresh = await _fresh_issue(session, issue.id)
        assert fresh.status == "in_progress"


async def test_second_resolution_uses_new_cycle_start(db_session_factory):
    """Resolution duration for cycle N must start at the reopen time."""
    settings = get_settings()
    admin = await create_admin(db_session_factory, "admin@example.com", role="admin")
    issue = await create_issue(db_session_factory, urgency="medium", status="assigned")
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.resolve_issue(session, issue=fresh, admin=a, settings=settings, notify=False)
        await session.commit()
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.reopen_issue(session, issue=fresh, admin=a, settings=settings)
        await session.commit()
    async with db_session_factory() as session:
        fresh = await _fresh_issue(session, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.resolve_issue(session, issue=fresh, admin=a, settings=settings, notify=False)
        await session.commit()
    async with db_session_factory() as session:
        cycles = (
            await session.execute(
                select(ResolutionCycle).where(ResolutionCycle.issue_id == issue.id).order_by(ResolutionCycle.cycle_number)
            )
        ).scalars().all()
        assert len(cycles) == 2
        cycle1 = cycles[1]
        assert cycle1.resolved_at is not None
        # Duration must be ~ (now - reopen), not the original creation time.
        duration = cycle1.resolution_duration_seconds
        assert duration is not None and duration >= 0
        delta_from_reopen = (cycle1.resolved_at - cycle1.started_at).total_seconds()
        assert abs(duration - delta_from_reopen) < 2
