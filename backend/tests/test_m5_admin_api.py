"""M5 admin API tests: reporter profile, communication, contact (DM), evidence."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models import Issue, IssueReport, Message, OutboundKind, OutboundMessage
from app.services.reporters import upsert_reporter
from admin_helpers import ADMIN_PASSWORD, create_admin, run_async

from conftest import TestSessionFactory

LOGIN_URL = "/api/v1/admin/auth/login"


def _login(client, email):
    resp = client.post(LOGIN_URL, json={"email": email, "password": ADMIN_PASSWORD})
    assert resp.status_code == 200


def _client_with_settings(**overrides):
    """Build an isolated TestClient whose settings dependency is overridden."""
    application = create_app()

    async def override_get_db():
        async with TestSessionFactory() as session:
            yield session

    application.dependency_overrides[get_db] = override_get_db
    application.dependency_overrides[get_settings] = lambda: Settings(**overrides)
    return TestClient(application)


def _seed_issue_with_reporter(db_factory):
    async def _run():
        async with db_factory() as session:
            reporter = await upsert_reporter(
                session,
                sender_id="8801711111111@c.us",
                sender_name="Rahim",
                channel_id="12025550123@g.us",
                channel_type="group",
            )
            message = Message(
                provider="waha",
                provider_message_id="wamid.m5api1",
                sender_id="8801711111111@c.us",
                channel_id="12025550123@g.us",
                channel_type="group",
                message_type="text",
                text="road broken",
                raw_payload={},
            )
            session.add(message)
            await session.flush()
            issue = Issue(
                ref_id="ISS-9200",
                title="Road damage",
                category="infrastructure",
                status="new",
                source_message_id=message.id,
            )
            session.add(issue)
            await session.flush()
            session.add(
                IssueReport(
                    issue_id=issue.id, message_id=message.id,
                    reporter_id="8801711111111@c.us", reporter_db_id=reporter.id,
                )
            )
            await session.commit()
            return issue.id
    return run_async(_run())


def test_reporter_endpoint_requires_auth(client, db_session_factory):
    issue_id = _seed_issue_with_reporter(db_session_factory)
    resp = client.get(f"/api/v1/admin/issues/{issue_id}/reporter")
    assert resp.status_code == 401


def test_reporter_endpoint_viewer_allowed(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    issue_id = _seed_issue_with_reporter(db_session_factory)
    _login(client, "viewer@example.com")
    resp = client.get(f"/api/v1/admin/issues/{issue_id}/reporter")
    assert resp.status_code == 200
    body = resp.json()
    assert body["reporter"] is not None
    assert body["reporter"]["profile_name"] == "Rahim"
    assert body["total_reports"] >= 1
    assert body["reporter"]["whatsapp_jid"] == "8801711111111@c.us"


def test_issue_detail_includes_reporter_and_evidence_blocks(client, db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    issue_id = _seed_issue_with_reporter(db_session_factory)
    _login(client, "viewer@example.com")
    resp = client.get(f"/api/v1/admin/issues/{issue_id}")
    assert resp.status_code == 200
    detail = resp.json()["detail"]
    assert detail["reporter"] is not None
    assert detail["evidence"] == []
    assert isinstance(detail["communication"], list)


def test_contact_disabled_returns_409(client, db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue_id = _seed_issue_with_reporter(db_session_factory)
    _login(client, "admin@example.com")
    resp = client.post(
        f"/api/v1/admin/issues/{issue_id}/contact",
        json={"text": "Hello there"},
        headers={"Origin": "http://localhost:3001"},
    )
    assert resp.status_code == 409
    assert "disabled" in resp.json()["detail"]


def test_contact_requires_admin_role(db_session_factory):
    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    issue_id = _seed_issue_with_reporter(db_session_factory)
    with _client_with_settings(whatsapp_admin_dm_enabled=True) as tc:
        _login(tc, "viewer@example.com")
        resp = tc.post(
            f"/api/v1/admin/issues/{issue_id}/contact",
            json={"text": "Hello"},
            headers={"Origin": "http://localhost:3001"},
        )
        assert resp.status_code == 403  # viewer cannot send


def test_contact_enqueues_admin_dm(db_session_factory):
    run_async(create_admin(db_session_factory, "admin@example.com", ADMIN_PASSWORD, role="admin"))
    issue_id = _seed_issue_with_reporter(db_session_factory)
    with _client_with_settings(whatsapp_admin_dm_enabled=True) as tc:
        _login(tc, "admin@example.com")
        resp = tc.post(
            f"/api/v1/admin/issues/{issue_id}/contact",
            json={"text": "Please provide more details"},
            headers={"Origin": "http://localhost:3001"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["outbound_id"] is not None

    async def _check():
        async with db_session_factory() as session:
            outbound = await session.get(OutboundMessage, body["outbound_id"])
            assert outbound is not None
            assert outbound.kind == OutboundKind.admin_dm.value
            assert outbound.text == "Please provide more details"
            return outbound
    run_async(_check())
