"""M4 admin API tests: SLA overview/issues/policies, follow-ups, notifications, RBAC."""

from datetime import datetime, timezone

from admin_helpers import ADMIN_PASSWORD, create_admin, create_issue, run_async, seed_sla_policies

LOGIN_URL = "/api/v1/admin/auth/login"


def _login(client, email, password=ADMIN_PASSWORD):
    resp = client.post(LOGIN_URL, json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp


# --- permissions ---------------------------------------------------------


def test_unauthenticated_sla_routes_rejected(client):
    for path in ["/api/v1/admin/sla/overview", "/api/v1/admin/sla/policies", "/api/v1/admin/followups", "/api/v1/admin/notifications"]:
        assert client.get(path).status_code == 401


def test_viewer_can_read_sla_overview(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    run_async(create_issue(db_session_factory, ref_id="ISS-SLA-API-1", urgency="high", status="new"))
    _login(client, "viewer@example.com")
    resp = client.get("/api/v1/admin/sla/overview")
    assert resp.status_code == 200
    body = resp.json()
    assert body["enabled"] is True
    assert body["on_track"] >= 1


def test_viewer_cannot_update_sla_policies(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    run_async(seed_sla_policies(db_session_factory))
    _login(client, "viewer@example.com")
    resp = client.patch(
        "/api/v1/admin/sla/policies",
        json={"policies": [{"urgency": "critical", "response_minutes": 20}]},
    )
    assert resp.status_code == 403


def test_admin_cannot_update_global_sla_policies(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    run_async(seed_sla_policies(db_session_factory))
    _login(client, "admin@example.com")
    resp = client.patch(
        "/api/v1/admin/sla/policies",
        json={"policies": [{"urgency": "critical", "response_minutes": 20}]},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "insufficient permissions"


def test_super_admin_can_update_sla_policies(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    run_async(seed_sla_policies(db_session_factory))
    _login(client, "boss@example.com")
    resp = client.patch(
        "/api/v1/admin/sla/policies",
        json={"policies": [{"urgency": "critical", "response_minutes": 25, "resolution_minutes": 300, "first_reminder_minutes": 15, "first_escalation_minutes": 45, "repeat_escalation_minutes": 30}]},
    )
    assert resp.status_code == 200
    critical = next(p for p in resp.json()["policies"] if p["urgency"] == "critical")
    assert critical["response_minutes"] == 25


def test_invalid_sla_policy_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    run_async(seed_sla_policies(db_session_factory))
    _login(client, "boss@example.com")
    resp = client.patch(
        "/api/v1/admin/sla/policies",
        json={"policies": [{"urgency": "critical", "repeat_escalation_minutes": 0}]},
    )
    assert resp.status_code == 422
    resp2 = client.patch(
        "/api/v1/admin/sla/policies",
        json={"policies": [{"urgency": "critical", "first_escalation_minutes": 5, "first_reminder_minutes": 60}]},
    )
    assert resp2.status_code == 422


# --- endpoints -----------------------------------------------------------


def test_sla_policies_listed(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    run_async(seed_sla_policies(db_session_factory))
    _login(client, "viewer@example.com")
    resp = client.get("/api/v1/admin/sla/policies")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["policies"]) == 5
    assert body["escalation"]["max_level"] == 3
    assert "waiting_policy" in body
    assert "notification_policy" in body


def test_sla_issues_list_with_filters(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    run_async(create_issue(db_session_factory, ref_id="ISS-SLA-F1", urgency="critical", status="new"))
    run_async(create_issue(db_session_factory, ref_id="ISS-SLA-F2", urgency="low", status="in_progress"))
    _login(client, "viewer@example.com")
    resp = client.get("/api/v1/admin/sla/issues", params={"urgency": "critical"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["urgency"] == "critical"
    resp2 = client.get("/api/v1/admin/sla/issues", params={"sla_state": "ON_TRACK"})
    assert resp2.status_code == 200


def test_followups_list_and_retry(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    issue = run_async(create_issue(db_session_factory, ref_id="ISS-SLA-RETRY", urgency="medium", status="new"))

    async def _seed_event():
        from sqlalchemy import select
        from app.models import FollowupEvent

        async with db_session_factory() as session:
            ev = FollowupEvent(
                issue_id=issue.id, rule_id="resolution_escalation_l1",
                event_type="ESCALATION", sla_type="resolution", level=1,
                status="executed", delivery_status="skipped_unconfigured",
                idempotency_key=f"{issue.id}:resolution_escalation_l1:1:retry-test",
            )
            session.add(ev)
            await session.commit()
            await session.refresh(ev)
            return ev.id

    event_id = run_async(_seed_event())
    _login(client, "admin@example.com")
    resp = client.get("/api/v1/admin/followups")
    assert resp.status_code == 200
    assert resp.json()["total"] == 1
    detail = client.get(f"/api/v1/admin/followups/{event_id}")
    assert detail.status_code == 200
    assert detail.json()["issue_ref"] == "ISS-SLA-RETRY"

    retry = client.post(f"/api/v1/admin/followups/{event_id}/retry")
    assert retry.status_code == 200
    assert retry.json()["retry_count"] >= 1
    # Delivery re-sent to super admins (level 2) / configured recipient.
    assert retry.json()["delivery_status"] in ("delivered", "skipped", "skipped_unconfigured")


def test_viewer_cannot_retry_followup(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    issue = run_async(create_issue(db_session_factory, ref_id="ISS-SLA-NORETRY", urgency="medium", status="new"))

    async def _seed_event():
        from app.models import FollowupEvent

        async with db_session_factory() as session:
            ev = FollowupEvent(
                issue_id=issue.id, rule_id="assignment_reminder",
                event_type="ASSIGNMENT_REMINDER", level=0, status="executed",
                idempotency_key=f"{issue.id}:assignment_reminder:0:no-retry",
            )
            session.add(ev)
            await session.commit()
            await session.refresh(ev)
            return ev.id

    event_id = run_async(_seed_event())
    _login(client, "viewer@example.com")
    resp = client.post(f"/api/v1/admin/followups/{event_id}/retry")
    assert resp.status_code == 403


def test_notifications_center(client, db_session_factory):
    admin = run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory, ref_id="ISS-SLA-NOTIF", urgency="medium", status="new"))

    async def _seed_notification():
        from app.models import AdminNotification

        async with db_session_factory() as session:
            n = AdminNotification(
                admin_id=admin.id,
                issue_id=issue.id,
                kind="reminder",
                title="Resolution reminder",
                body="ISS-SLA-NOTIF: still open.",
            )
            session.add(n)
            await session.commit()
            await session.refresh(n)
            return n.id

    notification_id = run_async(_seed_notification())
    _login(client, "admin@example.com")
    resp = client.get("/api/v1/admin/notifications")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["unread"] == 1

    read = client.post(f"/api/v1/admin/notifications/{notification_id}/read")
    assert read.status_code == 200
    body2 = client.get("/api/v1/admin/notifications").json()
    assert body2["unread"] == 0

    # read-all
    async def _seed_second():
        from app.models import AdminNotification

        async with db_session_factory() as session:
            session.add(
                AdminNotification(
                    admin_id=admin.id, issue_id=issue.id, kind="breach",
                    title="Breach", body="test",
                )
            )
            await session.commit()

    run_async(_seed_second())
    assert client.post("/api/v1/admin/notifications/read-all").status_code == 200
    body3 = client.get("/api/v1/admin/notifications").json()
    assert body3["unread"] == 0


def test_other_admins_cannot_read_others_notifications(client, db_session_factory):
    admin = run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    other = run_async(create_admin(db_session_factory, "other@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory, ref_id="ISS-SLA-OWN", urgency="medium", status="new"))

    async def _seed():
        from app.models import AdminNotification

        async with db_session_factory() as session:
            n = AdminNotification(
                admin_id=other.id, issue_id=issue.id, kind="reminder",
                title="Reminder", body="for other",
            )
            session.add(n)
            await session.commit()
            await session.refresh(n)
            return n.id

    notification_id = run_async(_seed())
    _login(client, "admin@example.com")
    resp = client.post(f"/api/v1/admin/notifications/{notification_id}/read")
    assert resp.status_code == 404  # not owned by this admin
def test_sla_clock_semantics(client, db_session_factory):
    """Future deadlines must report remaining seconds; past deadlines overdue."""
    from datetime import timedelta

    from app.models import IssueSla

    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    run_async(seed_sla_policies(db_session_factory))
    now = datetime.now(timezone.utc)
    on = run_async(create_issue(db_session_factory, ref_id="ISS-CLOCK-ON", urgency="high", status="new"))
    past = run_async(create_issue(db_session_factory, ref_id="ISS-CLOCK-PAST", urgency="high", status="new"))

    async def add_sla(issue_id, response_deadline, resolution_deadline):
        async with db_session_factory() as session:
            session.add(
                IssueSla(
                    issue_id=issue_id,
                    first_response_at=None,
                    response_deadline=response_deadline,
                    resolution_deadline=resolution_deadline,
                )
            )
            await session.commit()

    run_async(add_sla(on.id, now + timedelta(minutes=60), now + timedelta(days=1)))
    run_async(add_sla(past.id, now - timedelta(minutes=30), now + timedelta(days=1)))

    _login(client, "boss@example.com")

    overview = client.get("/api/v1/admin/sla/overview").json()
    assert overview["overdue"] == 1, overview
    high_bucket = next(b for b in overview["by_urgency"] if b["urgency"] == "high")
    assert high_bucket["open"] == 2
    assert high_bucket["overdue"] == 1

    items = client.get("/api/v1/admin/sla/issues?page_size=50").json()["items"]
    on_row = next(i for i in items if i["ref_id"] == "ISS-CLOCK-ON")
    past_row = next(i for i in items if i["ref_id"] == "ISS-CLOCK-PAST")
    assert on_row["remaining_seconds"] is not None and on_row["remaining_seconds"] > 0, on_row
    assert on_row["overdue_seconds"] is None, on_row
    assert past_row["remaining_seconds"] is None, past_row
    assert past_row["overdue_seconds"] is not None and past_row["overdue_seconds"] > 0, past_row
