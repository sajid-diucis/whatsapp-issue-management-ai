"""M4 SLA calculation tests: policy resolution, deadlines, state machine.

Pure deterministic tests - no AI, real timestamps only.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from admin_helpers import create_issue, seed_sla_policies
from app.core.config import get_settings
from app.models import SlaPolicy
from app.services import sla as sla_service


def _now():
    return datetime.now(timezone.utc)


def _state(issue, *, sla=None, response_deadline=None, resolution_deadline=None,
           wait=False, cont=True):
    return sla_service.determine_state(
        now=_now(),
        issue=issue,
        sla=sla,
        response_deadline=response_deadline,
        resolution_deadline=resolution_deadline,
        pause_escalation_on_waiting=True,
        continue_resolution_on_waiting=cont,
    )


# --- policy resolution ---------------------------------------------------


async def test_policy_for_urgency_prefers_enabled_db_row(db_session_factory):
    await seed_sla_policies(db_session_factory)
    settings = get_settings()
    async with db_session_factory() as session:
        policies = {p.urgency: p for p in (await session.execute(select(SlaPolicy))).scalars()}
    policy = sla_service.policy_for_urgency("critical", policies, settings.sla_default_policies)
    assert policy.response_minutes == 15
    assert policy.resolution_minutes == 240
    assert policy.first_escalation_minutes == 30


async def test_policy_falls_back_to_config_defaults(db_session_factory):
    settings = get_settings()
    async with db_session_factory() as session:
        policies = {p.urgency: p for p in (await session.execute(select(SlaPolicy))).scalars()}
    # Empty table -> config defaults.
    policy = sla_service.policy_for_urgency("critical", policies, settings.sla_default_policies)
    assert policy.response_minutes == 15
    policy_unknown = sla_service.policy_for_urgency(None, policies, settings.sla_default_policies)
    assert policy_unknown.response_minutes >= 0


async def test_policy_unknown_urgency_uses_unknown_defaults(db_session_factory):
    settings = get_settings()
    policy = sla_service.policy_for_urgency("weird", {}, settings.sla_default_policies)
    expected = settings.sla_default_policies.get("unknown") or settings.sla_default_policies["medium"]
    assert policy.response_minutes == expected["response_minutes"]


# --- deadline math -------------------------------------------------------


async def test_compute_deadlines(db_session_factory):
    created = _now()
    policy = sla_service.PolicyTimes(15, 240, 15, 30, 30)
    assert sla_service.compute_response_deadline(created, policy) == created + timedelta(minutes=15)
    assert sla_service.compute_resolution_deadline(created, policy) == created + timedelta(minutes=240)


async def test_compute_due_soon_at(db_session_factory):
    deadline = _now() + timedelta(hours=4)
    assert sla_service.compute_due_soon_at(deadline, 60) == deadline - timedelta(minutes=60)


# --- state machine -------------------------------------------------------


async def test_state_on_track(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="medium", status="new")
    now = _now()
    state = sla_service.determine_state(
        now=now, issue=issue, sla=None,
        response_deadline=now + timedelta(hours=2),
        resolution_deadline=now + timedelta(days=2),
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=True,
    )
    assert state == sla_service.STATE_ON_TRACK


async def test_state_due_soon(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="medium", status="new")
    now = _now()
    state = sla_service.determine_state(
        now=now, issue=issue, sla=None,
        response_deadline=None,
        resolution_deadline=now + timedelta(minutes=30),
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=True,
    )
    assert state == sla_service.STATE_DUE_SOON


async def test_state_breached_response(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="medium", status="new")
    now = _now()
    state = sla_service.determine_state(
        now=now, issue=issue, sla=None,
        response_deadline=now - timedelta(minutes=30),
        resolution_deadline=now + timedelta(days=2),
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=True,
    )
    assert state == sla_service.STATE_BREACHED


async def test_state_breached_resolution(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="medium", status="in_progress")
    now = _now()
    state = sla_service.determine_state(
        now=now, issue=issue, sla=None,
        response_deadline=None,
        resolution_deadline=now - timedelta(minutes=30),
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=True,
    )
    assert state == sla_service.STATE_BREACHED


async def test_state_escalated_when_breached(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="high", status="new")
    now = _now()
    sla = sla_service.IssueSla(issue_id=issue.id, escalation_level=2)
    state = sla_service.determine_state(
        now=now, issue=issue, sla=sla,
        response_deadline=now - timedelta(hours=2),
        resolution_deadline=now + timedelta(days=1),
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=True,
    )
    assert state == sla_service.STATE_ESCALATED


async def test_state_escalated_not_breached(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="medium", status="in_progress")
    now = _now()
    sla = sla_service.IssueSla(issue_id=issue.id, escalation_level=1)
    state = sla_service.determine_state(
        now=now, issue=issue, sla=sla,
        response_deadline=None,
        resolution_deadline=now + timedelta(days=2),
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=True,
    )
    assert state == sla_service.STATE_ESCALATED


async def test_state_completed_for_resolved(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="medium", status="resolved")
    now = _now()
    state = sla_service.determine_state(
        now=now, issue=issue, sla=None,
        response_deadline=now - timedelta(hours=1),
        resolution_deadline=now - timedelta(minutes=30),
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=True,
    )
    assert state == sla_service.STATE_COMPLETED


async def test_fulfilled_response_never_re_breaches(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="medium", status="in_progress")
    now = _now()
    sla = sla_service.IssueSla(
        issue_id=issue.id,
        first_response_at=now - timedelta(hours=3),
        response_deadline=now - timedelta(hours=1),  # past but fulfilled
        resolution_deadline=now + timedelta(days=2),
        escalation_level=0,
    )
    state = sla_service.determine_state(
        now=now, issue=issue, sla=sla,
        response_deadline=sla.response_deadline,
        resolution_deadline=sla.resolution_deadline,
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=True,
    )
    assert state == sla_service.STATE_ON_TRACK


async def test_state_paused_while_waiting(db_session_factory):
    issue = await create_issue(db_session_factory, urgency="medium", status="waiting")
    now = _now()
    sla = sla_service.IssueSla(issue_id=issue.id, waiting_started_at=now - timedelta(days=1))
    state = sla_service.determine_state(
        now=now, issue=issue, sla=sla,
        response_deadline=None,
        resolution_deadline=now + timedelta(days=1),
        pause_escalation_on_waiting=True, continue_resolution_on_waiting=False,
    )
    assert state == sla_service.STATE_PAUSED
