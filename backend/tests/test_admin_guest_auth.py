"""Guest (read-only viewer) login tests.

Guest login is a demo convenience gated by GUEST_LOGIN_ENABLED (default off).
These tests flip the env var + refresh the cached settings per test so the
default suite stays hermetic.
"""

import pytest

from app.core.config import get_settings

from admin_helpers import create_admin, run_async

GUEST_EMAIL = "guest@example.com"
GUEST_STATUS_URL = "/api/v1/admin/auth/guest-status"
GUEST_LOGIN_URL = "/api/v1/admin/auth/guest-login"
ME_URL = "/api/v1/admin/auth/me"
OVERVIEW_URL = "/api/v1/admin/dashboard/overview"


@pytest.fixture()
def guest_enabled(monkeypatch):
    """Enable guest login for one test and restore defaults afterwards."""
    monkeypatch.setenv("GUEST_LOGIN_ENABLED", "true")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("GUEST_LOGIN_ENABLED", raising=False)
    get_settings.cache_clear()


def test_guest_status_disabled_by_default(client):
    resp = client.get(GUEST_STATUS_URL)
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False


def test_guest_login_disabled_rejected(client):
    resp = client.post(GUEST_LOGIN_URL)
    assert resp.status_code == 403


def test_guest_login_enabled_creates_viewer(client, guest_enabled, db_session_factory):
    resp = client.post(GUEST_LOGIN_URL)
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == GUEST_EMAIL
    assert body["role"] == "viewer"
    assert "password_hash" not in resp.text
    assert "admin_session" in client.cookies

    me = client.get(ME_URL)
    assert me.status_code == 200
    assert me.json()["role"] == "viewer"


def test_guest_login_reuses_existing_viewer(client, guest_enabled, db_session_factory):
    run_async(create_admin(db_session_factory, GUEST_EMAIL, role="viewer", name="Guest"))
    resp = client.post(GUEST_LOGIN_URL)
    assert resp.status_code == 200
    assert resp.json()["role"] == "viewer"


def test_guest_login_refuses_non_viewer_account(client, guest_enabled, db_session_factory):
    run_async(create_admin(db_session_factory, GUEST_EMAIL, role="super_admin"))
    resp = client.post(GUEST_LOGIN_URL)
    assert resp.status_code == 403


def test_guest_can_read_but_cannot_write(client, guest_enabled, db_session_factory):
    client.post(GUEST_LOGIN_URL)
    # viewer can read dashboard overview
    resp = client.get(OVERVIEW_URL)
    assert resp.status_code == 200
    # viewer cannot create a team member (super_admin only)
    resp = client.post("/api/v1/admin/team", json={"email": "x@example.com", "role": "viewer"})
    assert resp.status_code == 403
