"""M4 follow-up worker tests: reminders, escalation, idempotency, cancellation, reopen."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from admin_helpers import create_admin, create_issue, seed_sla_policies
from app.core.config import get_settings
from app.models import Admin, AdminNotification, FollowupEvent, Issue, IssueSla
from app.services import followups, lifecycle

HOUR = timedelta(hours=1)


def _now():
    return datetime.now(timezone.utc)


async def _event_count(session, issue_id=None, event_type=None):
    stmt = select(func.count()).select_from(FollowupEvent)
    if issue_id is not None:
        stmt = stmt.where(FollowupEvent.issue_id == issue_id)
    if event_type is not None:
        stmt = stmt.where(FollowupEvent.event_type == event_type)
    return await session.scalar(stmt) or 0


async def test_assignment_reminder_for_unassigned_issue(db_session_factory):
    await seed_sla_policies(db_session_factory)
    settings = get_settings()
    await create_admin(db_session_factory, "admin1@example.com", role="admin")
    await create_admin(db_session_factory, "boss@example.com", role="super_admin")
    now = _now()
    issue = await create_issue(
        db_session_factory, ref_id="ISS-SLA-REMIND", urgency="medium", status="new",
        created_at=now - 7 * HOUR,
    )
    async with db_session_factory() as session:
        created = await followups.evaluate_open_issues(session, settings=settings, now=now)
        await session.commit()
        assert created >= 1
        ev = await session.scalar(
            select(FollowupEvent).where(
                FollowupEvent.issue_id == issue.id,
                FollowupEvent.event_type == "ASSIGNMENT_REMINDER",
            )
        )
        assert ev is not None
        notify_count = (
            await session.scalar(
                select(func.count()).select_from(AdminNotification).where(
                    AdminNotification.followup_event_id == ev.id
                )
            )
            or 0
        )
        assert notify_count >= 2  # both active admins notified on dashboard


async def test_second_evaluation_creates_no_duplicates(db_session_factory):
    await seed_sla_policies(db_session_factory)
    settings = get_settings()
    await create_admin(db_session_factory, "admin1@example.com", role="admin")
    now = _now()
    issue = await create_issue(
        db_session_factory, ref_id="ISS-SLA-DUP", urgency="medium", status="new",
        created_at=now - 7 * HOUR,
    )
    async with db_session_factory() as session:
        await followups.evaluate_open_issues(session, settings=settings, now=now)
        await session.commit()
        first = await _event_count(session, issue_id=issue.id)
        assert first >= 1
        # Same evaluation window again -> nothing new.
        await followups.evaluate_open_issues(session, settings=settings, now=now)
        await session.commit()
        second = await _event_count(session, issue_id=issue.id)
        assert second == first


async def test_escalation_ladder_created_when_overdue(db_session_factory):
    await seed_sla_policies(db_session_factory)
    settings = get_settings()
    await create_admin(db_session_factory, "boss@example.com", role="super_admin")
    now = _now()
    # Medium: first escalation at 720m (12h), repeat every 720m. At 13h -> level 1 only.
    issue = await create_issue(
        db_session_factory, ref_id="ISS-SLA-ESC", urgency="medium", status="new",
        created_at=now - 13 * HOUR,
    )
    async with db_session_factory() as session:
        await followups.evaluate_open_issues(session, settings=settings, now=now)
        await session.commit()
        evs = (
            await session.execute(
                select(FollowupEvent).where(
                    FollowupEvent.issue_id == issue.id,
                    FollowupEvent.event_type == "ESCALATION",
                )
            )
        ).scalars().all()
        assert len(evs) == 1
        assert evs[0].level == 1
        sla = await session.scalar(select(IssueSla).where(IssueSla.issue_id == issue.id))
        assert sla.escalation_level == 1


async def test_resolved_issue_is_not_evaluated(db_session_factory):
    await seed_sla_policies(db_session_factory)
    settings = get_settings()
    now = _now()
    issue = await create_issue(
        db_session_factory, ref_id="ISS-SLA-DONE", urgency="medium", status="resolved",
        created_at=now - 3 * 24 * HOUR,
    )
    async with db_session_factory() as session:
        created = await followups.evaluate_open_issues(session, settings=settings, now=now)
        await session.commit()
        assert created == 0
        assert await _event_count(session, issue_id=issue.id) == 0


async def test_cancel_followups_marks_scheduled_events_cancelled(db_session_factory):
    await seed_sla_policies(db_session_factory)
    settings = get_settings()
    issue = await create_issue(db_session_factory, ref_id="ISS-SLA-CANCEL", urgency="medium", status="new")
    async with db_session_factory() as session:
        session.add(
            FollowupEvent(
                issue_id=issue.id, rule_id="assignment_reminder",
                event_type="ASSIGNMENT_REMINDER", level=0, status="scheduled",
                idempotency_key=f"{issue.id}:assignment_reminder:0:cancel-test",
            )
        )
        await session.flush()
        await followups.cancel_followups(session, issue=issue, reason="resolved")
        await session.commit()
    async with db_session_factory() as session:
        ev = await session.scalar(
            select(FollowupEvent).where(FollowupEvent.rule_id == "assignment_reminder")
        )
        assert ev.status == "cancelled"
        assert "resolved" in (ev.reason or "")


async def test_waiting_reminder_follows_configured_interval(db_session_factory):
    await seed_sla_policies(db_session_factory)
    settings = get_settings()
    await create_admin(db_session_factory, "admin1@example.com", role="admin")
    now = _now()
    issue = await create_issue(
        db_session_factory, ref_id="ISS-SLA-WAIT", urgency="medium", status="waiting",
        created_at=now - 3 * 24 * HOUR,
    )
    async with db_session_factory() as session:
        sla = IssueSla(
            issue_id=issue.id,
            waiting_started_at=now - 25 * HOUR,
            waiting_reason="waiting on vendor",
        )
        session.add(sla)
        await session.commit()
    async with db_session_factory() as session:
        created = await followups.evaluate_open_issues(session, settings=settings, now=now)
        await session.commit()
        assert created >= 1
        ev = await session.scalar(
            select(FollowupEvent).where(
                FollowupEvent.issue_id == issue.id,
                FollowupEvent.event_type == "WAITING_REMINDER",
            )
        )
        assert ev is not None


async def test_reopen_reactivates_followups(db_session_factory):
    await seed_sla_policies(db_session_factory)
    settings = get_settings()
    admin = await create_admin(db_session_factory, "admin@example.com", role="admin")
    now = _now()
    issue = await create_issue(
        db_session_factory, ref_id="ISS-SLA-REACT", urgency="medium", status="assigned",
        created_at=now - 2 * 24 * HOUR,
    )
    async with db_session_factory() as session:
        fresh = await session.get(Issue, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.resolve_issue(session, issue=fresh, admin=a, settings=settings, notify=False)
        await session.commit()
    # Resolved -> the worker creates no reminder/breach/escalation events.
    async with db_session_factory() as session:
        await followups.evaluate_open_issues(session, settings=settings, now=now + 7 * HOUR)
        await session.commit()
        worker_events = (
            await session.execute(
                select(FollowupEvent).where(
                    FollowupEvent.issue_id == issue.id,
                    FollowupEvent.event_type.in_([
                        "ASSIGNMENT_REMINDER", "RESPONSE_REMINDER", "RESOLUTION_REMINDER",
                        "RESPONSE_BREACH", "RESOLUTION_BREACH", "ESCALATION", "WAITING_REMINDER",
                    ]),
                )
            )
        ).scalars().all()
        assert len(worker_events) == 0
    # Reopen -> new cycle is alive again.
    async with db_session_factory() as session:
        fresh = await session.get(Issue, issue.id)
        a = await session.get(Admin, admin.id)
        await lifecycle.reopen_issue(session, issue=fresh, admin=a, settings=settings)
        await session.commit()
    async with db_session_factory() as session:
        created = await followups.evaluate_open_issues(
            session, settings=settings, now=now + 7 * HOUR
        )
        await session.commit()
        assert created >= 1
        ev = await session.scalar(
            select(FollowupEvent).where(
                FollowupEvent.issue_id == issue.id,
                FollowupEvent.event_type == "RESOLUTION_REMINDER",
            )
        )
        assert ev is not None
