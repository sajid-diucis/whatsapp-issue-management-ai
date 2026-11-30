"""Admin authentication tests: login, logout, sessions, password change, rate limits."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.rate_limit import reset_failed_logins
from app.core.security import generate_session_token, hash_token
from app.models import AdminSession

from admin_helpers import ADMIN_PASSWORD, create_admin, run_async

LOGIN_URL = "/api/v1/admin/auth/login"
LOGOUT_URL = "/api/v1/admin/auth/logout"
ME_URL = "/api/v1/admin/auth/me"
CHANGE_PW_URL = "/api/v1/admin/auth/change-password"

RATE_KEY = "testclient"


@pytest.fixture(autouse=True)
def _clean_rate_limiter():
    reset_failed_logins(RATE_KEY)
    yield
    reset_failed_logins(RATE_KEY)


def test_login_success_sets_session_cookie(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin"))
    resp = client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "boss@example.com"
    assert "password_hash" not in resp.text
    assert "admin_session" in client.cookies
    assert len(client.cookies.get("admin_session")) >= 20


def test_me_returns_current_admin(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, role="super_admin", name="Boss"))
    client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    resp = client.get(ME_URL)
    assert resp.status_code == 200
    assert resp.json()["name"] == "Boss"
    assert resp.json()["role"] == "super_admin"


def test_me_without_session_rejected(client):
    resp = client.get(ME_URL)
    assert resp.status_code == 401


def test_me_with_invalid_session_rejected(client):
    client.cookies.set("admin_session", "not-a-real-token")
    resp = client.get(ME_URL)
    assert resp.status_code == 401


def test_me_with_expired_session_rejected(client, db_session_factory):
    admin = run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD))
    token = generate_session_token()

    async def _seed():
        async with db_session_factory() as session:
            session.add(
                AdminSession(
                    admin_id=admin.id,
                    token_hash=hash_token(token),
                    expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
                )
            )
            await session.commit()

    run_async(_seed())
    client.cookies.set("admin_session", token)
    resp = client.get(ME_URL)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "session expired"


def test_login_unknown_email_rejected(client):
    resp = client.post(LOGIN_URL, json={"email": "nobody@example.com", "password": ADMIN_PASSWORD})
    assert resp.status_code == 401


def test_login_wrong_password_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD))
    resp = client.post(LOGIN_URL, json={"email": "boss@example.com", "password": "WrongPassword1"})
    assert resp.status_code == 401


def test_login_disabled_account_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD, is_active=False))
    resp = client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    assert resp.status_code == 403
    assert resp.json()["detail"] == "account is disabled"


def test_login_rate_limit_after_repeated_failures(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD))
    for _ in range(10):
        resp = client.post(LOGIN_URL, json={"email": "boss@example.com", "password": "WrongPassword1"})
        assert resp.status_code == 401
    resp = client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    assert resp.status_code == 429


def test_logout_revokes_session(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD))
    client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    assert client.get(ME_URL).status_code == 200
    resp = client.post(LOGOUT_URL)
    assert resp.status_code == 200
    assert client.get(ME_URL).status_code == 401


def test_logout_requires_no_auth(client):
    # Logout is idempotent and safe without a session.
    assert client.post(LOGOUT_URL).status_code == 200


def test_change_password_success(client, db_session_factory):
    admin = run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD))
    client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    resp = client.post(
        CHANGE_PW_URL,
        json={"current_password": ADMIN_PASSWORD, "new_password": "NewPassword456!"},
    )
    assert resp.status_code == 200

    # Old session (current one) is preserved; old password no longer works.
    assert client.get(ME_URL).status_code == 200
    client.cookies.clear()
    old_login = client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    assert old_login.status_code == 401
    new_login = client.post(LOGIN_URL, json={"email": "boss@example.com", "password": "NewPassword456!"})
    assert new_login.status_code == 200


def test_change_password_wrong_current_rejected(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", ADMIN_PASSWORD))
    client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    resp = client.post(
        CHANGE_PW_URL,
        json={"current_password": "WrongPassword1", "new_password": "NewPassword456!"},
    )
    assert resp.status_code == 400


def test_login_case_insensitive_email(client, db_session_factory):
    run_async(create_admin(db_session_factory, "Boss@Example.COM", ADMIN_PASSWORD))
    resp = client.post(LOGIN_URL, json={"email": "boss@example.com", "password": ADMIN_PASSWORD})
    assert resp.status_code == 200
