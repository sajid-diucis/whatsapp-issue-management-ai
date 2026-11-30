"""Role-based access control tests (enforced server-side)."""

from admin_helpers import ADMIN_PASSWORD, create_admin, create_issue, run_async

LOGIN_URL = "/api/v1/admin/auth/login"


def _login(client, email, password=ADMIN_PASSWORD):
    resp = client.post(LOGIN_URL, json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp


def test_viewer_can_read_issues(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    run_async(create_issue(db_session_factory))
    _login(client, "viewer@example.com")
    resp = client.get("/api/v1/admin/issues")
    assert resp.status_code == 200
    assert resp.json()["total"] == 1


def test_viewer_cannot_update_issue(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "viewer@example.com")
    resp = client.patch(f"/api/v1/admin/issues/{issue.id}", json={"title": "hacked"})
    assert resp.status_code == 403
    assert resp.json()["detail"] == "insufficient permissions"


def test_viewer_cannot_resolve_issue(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "viewer@example.com")
    resp = client.post(f"/api/v1/admin/issues/{issue.id}/resolve", json={})
    assert resp.status_code == 403


def test_admin_cannot_manage_team(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "admin@example.com")
    resp = client.get("/api/v1/admin/team")
    assert resp.status_code == 403


def test_admin_cannot_create_team_member(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "admin@example.com")
    resp = client.post(
        "/api/v1/admin/team",
        json={"email": "new@example.com", "password": ADMIN_PASSWORD, "role": "admin"},
    )
    assert resp.status_code == 403


def test_super_admin_can_manage_team(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    _login(client, "boss@example.com")
    resp = client.get("/api/v1/admin/team")
    assert resp.status_code == 200
    assert resp.json()["items"][0]["email"] == "boss@example.com"


def test_admin_can_write_issues(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "admin@example.com")
    resp = client.post(f"/api/v1/admin/issues/{issue.id}/assign", json={"assignee_id": None})
    assert resp.status_code == 200


def test_cross_origin_state_change_without_session_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "admin@example.com")
    client.post("/api/v1/admin/auth/logout")
    resp = client.post(
        f"/api/v1/admin/issues/{issue.id}/assign",
        json={"assignee_id": None},
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "cross-origin request rejected"


def test_cross_origin_state_change_with_session_allowed(client, db_session_factory):
    # CSRF protection comes from the SameSite=Lax session cookie: browsers
    # never attach a Lax cookie to a cross-site POST, so a request carrying the
    # cookie is same-site by construction and may present any preview Origin
    # (forwarded port URL, `null`, github.dev host).
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "admin@example.com")
    resp = client.post(
        f"/api/v1/admin/issues/{issue.id}/assign",
        json={"assignee_id": None},
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code == 200


def test_null_origin_with_session_allowed(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "admin@example.com")
    resp = client.post(
        f"/api/v1/admin/issues/{issue.id}/assign",
        json={"assignee_id": None},
        headers={"Origin": "null"},
    )
    assert resp.status_code == 200


def test_null_origin_without_session_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue = run_async(create_issue(db_session_factory))
    _login(client, "admin@example.com")
    client.post("/api/v1/admin/auth/logout")
    resp = client.post(
        f"/api/v1/admin/issues/{issue.id}/assign",
        json={"assignee_id": None},
        headers={"Origin": "null"},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "cross-origin request rejected"


def test_deactivated_admin_session_rejected(client, db_session_factory):
    admin = run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    _login(client, "admin@example.com")
    assert client.get("/api/v1/admin/auth/me").status_code == 200

    async def _deactivate():
        async with db_session_factory() as session:
            from sqlalchemy import select
            from app.models import Admin
            row = await session.scalar(select(Admin).where(Admin.id == admin.id))
            row.is_active = False
            await session.commit()

    run_async(_deactivate())
    resp = client.get("/api/v1/admin/auth/me")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "account disabled"


def test_unauthenticated_admin_routes_rejected(client):
    resp = client.get("/api/v1/admin/issues")
    assert resp.status_code == 401
    resp = client.get("/api/v1/admin/dashboard/overview")
    assert resp.status_code == 401
    resp = client.get("/api/v1/admin/analytics")
    assert resp.status_code == 401
