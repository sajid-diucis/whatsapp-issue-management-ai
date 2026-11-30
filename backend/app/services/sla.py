"""Deterministic SLA calculations and state machine (M4).

No AI anywhere in this module: every deadline, state, and escalation decision
is computed from stored timestamps and the per-urgency ``SlaPolicy`` row.
State names follow the spec: ON_TRACK, DUE_SOON, BREACHED, ESCALATED, PAUSED,
COMPLETED. States are derived on demand from timestamps so a stale DB field
can never mislead the engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.models import Issue, IssueSla, SlaPolicy

# State names (spec section 7)
STATE_ON_TRACK = "ON_TRACK"
STATE_DUE_SOON = "DUE_SOON"
STATE_BREACHED = "BREACHED"
STATE_ESCALATED = "ESCALATED"
STATE_PAUSED = "PAUSED"
STATE_COMPLETED = "COMPLETED"

# Escalation level names (spec section 6 rule 4)
ESCALATION_LEVELS = {
    1: "assigned_admin",
    2: "super_admin",
    3: "escalation_recipient",
}

DEFAULT_URGENCIES = ["critical", "high", "medium", "low", "unknown"]


@dataclass(frozen=True)
class PolicyTimes:
    response_minutes: int
    resolution_minutes: int
    first_reminder_minutes: int
    first_escalation_minutes: int
    repeat_escalation_minutes: int

    @property
    def response_delta(self) -> timedelta:
        return timedelta(minutes=self.response_minutes)

    @property
    def first_reminder_delta(self) -> timedelta:
        return timedelta(minutes=self.first_reminder_minutes)

    @property
    def first_escalation_delta(self) -> timedelta:
        return timedelta(minutes=self.first_escalation_minutes)

    @property
    def repeat_escalation_delta(self) -> timedelta:
        return timedelta(minutes=self.repeat_escalation_minutes)

    @property
    def resolution_delta(self) -> timedelta:
        return timedelta(minutes=self.resolution_minutes)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt):
    """Normalize naive (SQLite) timestamps to tz-aware UTC for comparisons."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def policy_for_urgency(urgency: str | None, policies: dict[str, SlaPolicy], defaults: dict) -> PolicyTimes:
    """Resolve the effective policy times for an issue urgency.

    Precedence: enabled DB policy row > bundled default map > medium fallback.
    """
    key = (urgency or "unknown").strip().lower() or "unknown"
    row = policies.get(key)
    if row is not None and row.enabled:
        return PolicyTimes(
            response_minutes=row.response_minutes,
            resolution_minutes=row.resolution_minutes,
            first_reminder_minutes=row.first_reminder_minutes,
            first_escalation_minutes=row.first_escalation_minutes,
            repeat_escalation_minutes=row.repeat_escalation_minutes,
        )
    cfg = defaults.get(key) or defaults.get("unknown") or defaults.get("medium")
    if cfg:
        return PolicyTimes(
            response_minutes=int(cfg.get("response_minutes", 360)),
            resolution_minutes=int(cfg.get("resolution_minutes", 2880)),
            first_reminder_minutes=int(cfg.get("first_reminder_minutes", 360)),
            first_escalation_minutes=int(cfg.get("first_escalation_minutes", 720)),
            repeat_escalation_minutes=int(cfg.get("repeat_escalation_minutes", 720)),
        )
    return PolicyTimes(360, 2880, 360, 720, 720)


def compute_response_deadline(created_at: datetime, policy: PolicyTimes) -> datetime:
    return created_at + policy.response_delta


def compute_resolution_deadline(created_at: datetime, policy: PolicyTimes) -> datetime:
    return created_at + policy.resolution_delta


def compute_due_soon_at(deadline: datetime, due_soon_minutes: int) -> datetime:
    return deadline - timedelta(minutes=due_soon_minutes)


def determine_state(
    *,
    now: datetime,
    issue: Issue,
    sla: Optional[IssueSla],
    response_deadline: Optional[datetime],
    resolution_deadline: Optional[datetime],
    pause_escalation_on_waiting: bool,
    continue_resolution_on_waiting: bool,
) -> str:
    """Derive the current combined SLA state from timestamps (deterministic)."""
    now = as_utc(now)
    response_deadline = as_utc(response_deadline)
    resolution_deadline = as_utc(resolution_deadline)
    waiting_started_at = as_utc(sla.waiting_started_at) if sla is not None else None
    if issue.status in ("resolved", "closed"):
        return STATE_COMPLETED

    # PAUSED applies only while WAITING and escalation pausing is enabled.
    if issue.status == "waiting" and pause_escalation_on_waiting:
        if waiting_started_at is not None and continue_resolution_on_waiting is False:
            return STATE_PAUSED
        # If resolution continues while waiting, we still report the active
        # clock but mark PAUSED only for the escalation dimension; for the
        # combined view, waiting + resolution paused -> PAUSED.
        if continue_resolution_on_waiting is False:
            return STATE_PAUSED

    escalated = sla is not None and sla.escalation_level is not None and sla.escalation_level >= 1
    # A fulfilled response clock is no longer active (never re-breaches).
    response_fulfilled = sla is not None and sla.first_response_at is not None
    response_active = None if response_fulfilled else response_deadline
    # Any breached clock (that is still running) drives BREACHED.
    resolution_overdue = resolution_deadline is not None and now > resolution_deadline and issue.status not in ("resolved", "closed")
    response_overdue = (
        response_active is not None
        and now > response_active
        and issue.status not in ("resolved", "closed")
    )
    if resolution_overdue or response_overdue:
        return STATE_BREACHED if not escalated else STATE_ESCALATED
    if escalated:
        return STATE_ESCALATED

    # DUE_SOON when within the due-soon window of either active clock.
    due_soon_minutes = 60
    for deadline in (response_active, resolution_deadline):
        if deadline is None:
            continue
        if deadline - timedelta(minutes=due_soon_minutes) <= now < deadline:
            return STATE_DUE_SOON

    return STATE_ON_TRACK
