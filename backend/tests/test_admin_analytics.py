"""Dashboard overview, analytics, and settings tests (real data only)."""

from datetime import datetime, timedelta, timezone

from admin_helpers import ADMIN_PASSWORD, create_admin, create_issue, run_async

LOGIN_URL = "/api/v1/admin/auth/login"
ROLE_ADMIN_EMAIL = "admin@example.com"


def _login(client):
    resp = client.post(LOGIN_URL, json={"email": ROLE_ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert resp.status_code == 200


def _seed(client, db_session_factory):
    run_async(create_admin(db_session_factory, ROLE_ADMIN_EMAIL, ADMIN_PASSWORD, role="admin"))
    _login(client)


def test_dashboard_overview_empty_db(client, db_session_factory):
    _seed(client, db_session_factory)
    resp = client.get("/api/v1/admin/dashboard/overview")
    assert resp.status_code == 200
    body = resp.json()
    cards = body["cards"]
    assert cards["total"] == 0
    assert cards["new"] == 0
    assert cards["active"] == 0
    assert cards["resolved"] == 0
    assert cards["overdue"] == 0
    assert cards["reported_today"] == 0
    assert body["recent_issues"] == []
    assert len(body["charts"]["over_time"]) == 14


def test_dashboard_overview_with_data(client, db_session_factory):
    _seed(client, db_session_factory)
    run_async(create_issue(db_session_factory, title="A", status="new"))
    run_async(create_issue(db_session_factory, title="B", status="in_progress"))
    run_async(create_issue(db_session_factory, title="C", status="resolved"))
    resp = client.get("/api/v1/admin/dashboard/overview")
    cards = resp.json()["cards"]
    assert cards["total"] == 3
    assert cards["new"] == 1
    assert cards["active"] == 1
    assert cards["resolved"] == 1
    assert len(resp.json()["recent_issues"]) == 3


def test_dashboard_activity_empty(client, db_session_factory):
    _seed(client, db_session_factory)
    resp = client.get("/api/v1/admin/dashboard/activity")
    assert resp.status_code == 200
    assert resp.json()["items"] == []


def test_dashboard_activity_lists_events(client, db_session_factory):
    _seed(client, db_session_factory)
    issue = run_async(create_issue(db_session_factory, title="Recent issue"))
    # A status change produces an activity row.
    client.post(f"/api/v1/admin/issues/{issue.id}/status", json={"status": "in_progress"})
    resp = client.get("/api/v1/admin/dashboard/activity")
    items = resp.json()["items"]
    assert any(i["issue_ref"] == issue.ref_id for i in items)


def test_analytics_empty_db(client, db_session_factory):
    _seed(client, db_session_factory)
    resp = client.get("/api/v1/admin/analytics")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_issues"] == 0
    assert body["open_issues"] == 0
    assert body["resolved_issues"] == 0
    assert body["resolution_rate"] == 0.0
    assert body["avg_resolution_hours"] is None
    assert body["overdue_count"] == 0
    assert body["duplicates"]["total_reports"] == 0
    assert len(body["over_time"]["daily"]) == 30


def test_analytics_with_data(client, db_session_factory):
    _seed(client, db_session_factory)
    run_async(create_issue(db_session_factory, title="Open", status="new"))
    run_async(create_issue(db_session_factory, title="Working", status="in_progress"))
    run_async(create_issue(db_session_factory, title="Fixed", status="resolved", resolved_at=datetime.now(timezone.utc)))
    resp = client.get("/api/v1/admin/analytics")
    body = resp.json()
    assert body["total_issues"] == 3
    assert body["open_issues"] == 2
    assert body["resolved_issues"] == 1
    assert body["resolution_rate"] == round(1 / 3, 4)
    # at least one open issue created just now is not overdue
    assert body["overdue_count"] == 0
    by_status = {s["status"]: s["count"] for s in body["by_status"]}
    assert by_status["new"] == 1


def test_settings_whitelist_excludes_secrets(client, db_session_factory):
    _seed(client, db_session_factory)
    resp = client.get("/api/v1/admin/settings")
    assert resp.status_code == 200
    text = resp.text.lower()
    for secret_word in ["api_key", "admin_api_key", "waha_webhook_secret", "groq_api_key", "password_hash", "database_url"]:
        assert secret_word not in text, f"settings leaked {secret_word}"
    body = resp.json()
    assert isinstance(body["system"]["app_name"], str) and body["system"]["app_name"]
    assert "new" in body["system"]["status_options"]
    assert "critical" in body["system"]["urgency_options"]


def test_charts_use_real_categories(client, db_session_factory):
    _seed(client, db_session_factory)
    run_async(create_issue(db_session_factory, category="electrical"))
    run_async(create_issue(db_session_factory, category="electrical"))
    run_async(create_issue(db_session_factory, category="road"))
    resp = client.get("/api/v1/admin/dashboard/overview")
    by_category = {c["category"]: c["count"] for c in resp.json()["charts"]["by_category"]}
    assert by_category["electrical"] == 2
    assert by_category["road"] == 1
