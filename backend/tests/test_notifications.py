"""Outbound milestone tests: WAHA outbound, templates, ack outbox, resolution.

WAHA API and Groq are mocked - no real WhatsApp account or API key is used.
"""

import asyncio
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.ai.schemas import ExtractionResult, Intent, Urgency
from app.api.deps import get_db, get_settings
from app.core.config import Settings
from app.jobs.worker import run_once
from app.main import create_app
from app.models import (
    BackgroundJob,
    Issue,
    IssueStatusEvent,
    JobStatus,
    Message,
    MessageExtraction,
    MessageStatus,
    OutboundKind,
    OutboundMessage,
    OutboundStatus,
)
from app.notifications.service import should_acknowledge
from app.notifications.templates import acknowledgement_text, language_key, resolution_text
from app.providers.base import NonRetryableProviderError, RetryableProviderError
from app.providers.waha.provider import WAHAProvider

from conftest import TestSessionFactory

WEBHOOK_URL = "/api/v1/webhooks/waha"
WAHA_SECRET = "test-waha-secret"


# ---------------------------------------------------------------------------
# Unit: templates & acknowledgement decision
# ---------------------------------------------------------------------------


def test_language_key_mapping():
    assert language_key("bn") == "bn"
    assert language_key("en-bn") == "banglish"
    assert language_key("bn-en") == "banglish"
    assert language_key("banglish") == "banglish"
    assert language_key("en") == "en"
    assert language_key(None) == "en"
    assert language_key("fr") == "en"


def test_ack_templates_include_issue_ref():
    bangla = acknowledgement_text("bn", "ISS-0001")
    assert "\u09b8\u09ae\u09b8\u09cd\u09af\u09be" in bangla  # "Somossa"
    assert "ISS-0001" in bangla
    english = acknowledgement_text("en", "ISS-0001")
    assert "Issue: ISS-0001" in english
    assert "ISS-0001" not in acknowledgement_text("en")


def test_resolution_templates_localized():
    assert "resolved" in resolution_text("en", "ISS-0002")
    assert "ISS-0002" in resolution_text("bn", "ISS-0002")


def test_should_acknowledge_rules():
    settings = Settings(ack_confidence_threshold=0.6)

    class E:
        def __init__(self, is_issue, intent, confidence):
            self.is_issue = is_issue
            self.intent = intent
            self.confidence = confidence

    assert should_acknowledge(E(True, Intent.new_issue.value, 0.9), settings) is True
    assert should_acknowledge(E(True, Intent.additional_information.value, 0.8), settings) is True
    assert should_acknowledge(E(True, Intent.unresolved.value, 0.7), settings) is True
    assert should_acknowledge(E(False, Intent.unrelated.value, 0.9), settings) is False
    assert should_acknowledge(E(True, Intent.unclear.value, 0.9), settings) is False
    assert should_acknowledge(E(True, Intent.reported_resolved.value, 0.9), settings) is False
    assert should_acknowledge(E(True, Intent.new_issue.value, 0.3), settings) is False


# ---------------------------------------------------------------------------
# Unit: WAHA outbound send_text
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no json body")
        return self._payload


class _FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, json=None, headers=None):
        self.calls.append((url, json, headers))
        return self.responses.pop(0)


def _waha_settings(**overrides):
    return Settings(waha_api_key="test-waha-api-key", **overrides)


async def test_waha_send_text_builds_correct_request(monkeypatch):
    fake = _FakeClient([_FakeResponse(200, {"message": {"id": "wamid.out1"}})])
    monkeypatch.setattr("app.providers.waha.provider.httpx.AsyncClient", lambda **k: fake)

    provider = WAHAProvider(_waha_settings())
    message_id = await provider.send_text("8801711111111@c.us", "Hello", reply_to="true_xyz")

    assert message_id == "wamid.out1"
    url, payload, headers = fake.calls[0]
    assert url.endswith("/api/sendText")
    assert payload["session"] == "default"
    assert payload["chatId"] == "8801711111111@c.us"
    assert payload["text"] == "Hello"
    assert payload["reply_to"] == "true_xyz"
    assert headers["X-Api-Key"] == "test-waha-api-key"


async def test_waha_send_text_omits_reply_to_when_missing(monkeypatch):
    fake = _FakeClient([_FakeResponse(200, {"id": "wamid.out2"})])
    monkeypatch.setattr("app.providers.waha.provider.httpx.AsyncClient", lambda **k: fake)

    provider = WAHAProvider(_waha_settings())
    message_id = await provider.send_text("12025550123@c.us", "Hi")

    assert message_id == "wamid.out2"
    _, payload, _ = fake.calls[0]
    assert "reply_to" not in payload


async def test_waha_send_text_retryable_on_429_and_network(monkeypatch):
    fake = _FakeClient([_FakeResponse(429, payload={})])
    monkeypatch.setattr("app.providers.waha.provider.httpx.AsyncClient", lambda **k: fake)
    provider = WAHAProvider(_waha_settings())
    with pytest.raises(RetryableProviderError):
        await provider.send_text("8801711111111@c.us", "Hello")

    def _boom(**kwargs):
        raise httpx.ConnectError("down", request=httpx.Request("POST", "http://waha"))

    monkeypatch.setattr("app.providers.waha.provider.httpx.AsyncClient", _boom)
    with pytest.raises(RetryableProviderError):
        await provider.send_text("8801711111111@c.us", "Hello")


async def test_waha_send_text_non_retryable_on_400(monkeypatch):
    fake = _FakeClient([_FakeResponse(400, payload={})])
    monkeypatch.setattr("app.providers.waha.provider.httpx.AsyncClient", lambda **k: fake)
    provider = WAHAProvider(_waha_settings())
    with pytest.raises(NonRetryableProviderError):
        await provider.send_text("invalid@c.us", "Hello")


async def test_waha_send_text_requires_api_key():
    provider = WAHAProvider(Settings(waha_api_key=""))
    with pytest.raises(NonRetryableProviderError):
        await provider.send_text("8801711111111@c.us", "Hello")


async def test_meta_send_text_not_implemented():
    from app.providers.meta.provider import MetaCloudAPIProvider

    provider = MetaCloudAPIProvider(_waha_settings())
    with pytest.raises(NonRetryableProviderError):
        await provider.send_text("8801711111111@c.us", "Hello")


# ---------------------------------------------------------------------------
# Worker integration: acknowledgement outbox
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _worker_uses_test_session_factory(db_session_factory, monkeypatch):
    import app.jobs.worker as worker

    monkeypatch.setattr(worker, "session_factory", db_session_factory)


class _FakeAI:
    name = "groq"

    def __init__(self, result):
        self.result = result
        self.calls = []

    def model_name(self):
        return "fake-model"

    async def extract(self, text):
        self.calls.append(text)
        return self.result


class _FakeSender:
    def __init__(self, error=None, response_id="wamid.sent"):
        self.error = error
        self.response_id = response_id
        self.calls = []

    async def send_text(self, chat_id, text, *, reply_to=None):
        self.calls.append({"chat_id": chat_id, "text": text, "reply_to": reply_to})
        if self.error is not None:
            raise self.error
        return self.response_id


def _result(
    *,
    intent=Intent.new_issue,
    is_issue=True,
    confidence=0.9,
    language="en",
    title="Street light not working",
):
    return ExtractionResult(
        is_issue=is_issue,
        issue_title=title,
        problem_description="the light is broken",
        category="lighting",
        location="near school",
        urgency=Urgency.medium,
        intent=intent,
        confidence=confidence,
        missing_information=None,
        language=language,
    )


def _enabled_settings(**overrides):
    base = dict(
        whatsapp_ack_enabled=True,
        whatsapp_resolution_notify_enabled=False,
        ack_confidence_threshold=0.6,
        job_max_attempts=3,
    )
    base.update(overrides)
    return Settings(**base)


async def _seed_message_and_job(session_factory, *, text="The street light near the school is not working"):
    async with session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id="wamid.ack1",
            sender_id="8801711111111@c.us",
            channel_id="8801711111111@c.us",
            channel_type="private",
            message_type="text",
            text=text,
            raw_payload={"type": "text"},
            processing_status=MessageStatus.queued,
        )
        session.add(message)
        await session.flush()
        message_id = message.id
        session.add(
            BackgroundJob(
                job_type="process_message",
                payload={"message_id": message_id},
                status=JobStatus.queued,
                attempts=0,
                max_attempts=3,
            )
        )
        await session.commit()
        return message_id


async def test_worker_acks_genuine_report_and_sends(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", _enabled_settings)
    fake_ai = _FakeAI(_result())
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    message_id = await _seed_message_and_job(db_session_factory)

    processed = await run_once(limit=5)
    assert processed == 2  # process_message job + send_outbound job

    async with db_session_factory() as session:
        message = await session.get(Message, message_id)
        assert message.processing_status == MessageStatus.processed

        extraction = await session.scalar(
            select(MessageExtraction).where(MessageExtraction.message_id == message_id)
        )
        assert extraction is not None and extraction.intent == "new_issue"

        issue = await session.scalar(select(Issue).where(Issue.source_message_id == message_id))
        assert issue is not None
        assert issue.ref_id == f"ISS-{issue.id:04d}"
        assert issue.status == "new"

        outbound = await session.scalar(
            select(OutboundMessage).where(OutboundMessage.kind == OutboundKind.ack.value)
        )
        assert outbound is not None
        assert outbound.status == OutboundStatus.sent.value
        assert outbound.message_id == message_id
        assert outbound.channel_id == "8801711111111@c.us"
        assert outbound.reply_to == "wamid.ack1"
        assert "ISS-" in outbound.text

    assert sender.calls[0]["chat_id"] == "8801711111111@c.us"
    assert sender.calls[0]["reply_to"] == "wamid.ack1"


async def test_worker_ack_bangla_template(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", _enabled_settings)
    fake_ai = _FakeAI(_result(language="bn", title="\u0995\u09be\u09b0\u09c7\u09a8\u09cd\u099f \u09a8\u09c7\u0987"))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    await _seed_message_and_job(db_session_factory, text="amader area te current nai")
    await run_once(limit=5)

    async with db_session_factory() as session:
        outbound = await session.scalar(
            select(OutboundMessage).where(OutboundMessage.kind == OutboundKind.ack.value)
        )
        assert outbound is not None
        assert outbound.language == "bn"
        assert "\u09b8\u09ae\u09b8\u09cd\u09af\u09be" in outbound.text  # Bangla "Somossa"


async def test_worker_no_ack_when_disabled(monkeypatch, db_session_factory):
    monkeypatch.setattr(
        "app.jobs.worker.get_settings", lambda: Settings(whatsapp_ack_enabled=False)
    )
    fake_ai = _FakeAI(_result())
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    await _seed_message_and_job(db_session_factory)
    await run_once(limit=5)

    async with db_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(OutboundMessage)) == 0
        send_jobs = await session.scalar(
            select(func.count()).select_from(BackgroundJob).where(BackgroundJob.job_type == "send_outbound")
        )
        assert send_jobs == 0


async def test_worker_no_ack_for_unrelated(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", _enabled_settings)
    fake_ai = _FakeAI(_result(intent=Intent.unrelated, is_issue=False, confidence=0.99))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    message_id = await _seed_message_and_job(db_session_factory, text="good morning everyone")
    await run_once(limit=5)

    async with db_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(OutboundMessage)) == 0
        message = await session.get(Message, message_id)
        assert message.processing_status == MessageStatus.processed


async def test_worker_ack_idempotent_under_duplicate_jobs(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", _enabled_settings)
    fake_ai = _FakeAI(_result())
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    message_id = await _seed_message_and_job(db_session_factory)
    async with db_session_factory() as session:
        session.add(
            BackgroundJob(
                job_type="process_message",
                payload={"message_id": message_id},
                status=JobStatus.queued,
                attempts=0,
                max_attempts=3,
            )
        )
        await session.commit()

    await run_once(limit=5)

    async with db_session_factory() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(OutboundMessage)
            .where(OutboundMessage.kind == OutboundKind.ack.value)
        )
        assert count == 1


async def test_worker_group_message_ack_to_group(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", _enabled_settings)
    fake_ai = _FakeAI(_result())
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    async with db_session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id="wamid.group1",
            sender_id="8801711111111@c.us",
            channel_id="120363000000000000@g.us",
            channel_type="group",
            message_type="text",
            text="amader para te pani nai",
            raw_payload={"type": "text"},
            processing_status=MessageStatus.queued,
        )
        session.add(message)
        await session.flush()
        session.add(
            BackgroundJob(
                job_type="process_message",
                payload={"message_id": message.id},
                status=JobStatus.queued,
                attempts=0,
                max_attempts=3,
            )
        )
        await session.commit()

    await run_once(limit=5)

    async with db_session_factory() as session:
        outbound = await session.scalar(
            select(OutboundMessage).where(OutboundMessage.kind == OutboundKind.ack.value)
        )
        assert outbound is not None
        assert outbound.channel_id == "120363000000000000@g.us"
        assert outbound.channel_type == "group"

    assert sender.calls[0]["chat_id"] == "120363000000000000@g.us"


async def test_send_outbound_retries_then_fails(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", lambda: _enabled_settings(job_max_attempts=2))
    fake_ai = _FakeAI(_result())
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender(error=RetryableProviderError("temporary"))
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    await _seed_message_and_job(db_session_factory)

    # First run: process + enqueue; send attempt fails -> requeued with backoff.
    processed = await run_once(limit=5)
    assert processed == 1

    async with db_session_factory() as session:
        outbound = await session.scalar(select(OutboundMessage))
        assert outbound.status == OutboundStatus.pending.value
        send_job = await session.scalar(
            select(BackgroundJob).where(BackgroundJob.job_type == "send_outbound")
        )
        assert send_job.status == JobStatus.queued
        assert send_job.attempts == 1

    await asyncio.sleep(0.2)  # let the backoff window pass

    await run_once(limit=5)

    async with db_session_factory() as session:
        outbound = await session.scalar(select(OutboundMessage))
        assert outbound.status == OutboundStatus.failed.value
        assert "temporary" in outbound.error_info
        send_job = await session.scalar(
            select(BackgroundJob).where(BackgroundJob.job_type == "send_outbound")
        )
        assert send_job.status == JobStatus.failed


async def test_send_outbound_non_retryable_deadletters(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", lambda: _enabled_settings())
    fake_ai = _FakeAI(_result())
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender(error=NonRetryableProviderError("bad destination"))
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    await _seed_message_and_job(db_session_factory)
    await run_once(limit=5)

    async with db_session_factory() as session:
        outbound = await session.scalar(select(OutboundMessage))
        assert outbound.status == OutboundStatus.failed.value
        send_job = await session.scalar(
            select(BackgroundJob).where(BackgroundJob.job_type == "send_outbound")
        )
        assert send_job.status == JobStatus.failed


# ---------------------------------------------------------------------------
# Outbound webhook events must not re-enter ingestion
# ---------------------------------------------------------------------------


def test_outbound_fromMe_webhook_not_ingested(client):
    payload = {
        "event": "message",
        "session": "default",
        "payload": {
            "id": "true_OURSESSION@c.us_AAA",
            "timestamp": 1700000000,
            "from": "8801711111111@c.us",
            "fromMe": True,
            "to": "8801711111111@c.us",
            "body": "Apnar problem report peyechi...",
            "hasMedia": False,
        },
    }
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    response = client.post(
        WEBHOOK_URL,
        content=body,
        headers={
            "content-type": "application/json",
            "x-webhook-hmac": hmac.new(WAHA_SECRET.encode(), body, hashlib.sha512).hexdigest(),
        },
    )
    assert response.status_code == 200
    assert response.json() == {"status": "ignored", "messages": 0}


# ---------------------------------------------------------------------------
# Admin resolution notifications
# ---------------------------------------------------------------------------


def _admin_client(*, admin_key="test-admin-key", resolution_notify=False):
    settings = Settings(
        admin_api_key=admin_key,
        whatsapp_resolution_notify_enabled=resolution_notify,
        whatsapp_ack_enabled=False,
    )
    application = create_app()

    async def override_get_db():
        async with TestSessionFactory() as session:
            yield session

    application.dependency_overrides[get_db] = override_get_db
    application.dependency_overrides[get_settings] = lambda: settings
    return TestClient(application)


async def _seed_issue(db_session_factory, *, provider_message_id="wamid.iss1"):
    async with db_session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id=provider_message_id,
            sender_id="8801711111111@c.us",
            channel_id="8801711111111@c.us",
            channel_type="private",
            message_type="text",
            text="pani nai",
            raw_payload={"type": "text"},
            processing_status=MessageStatus.processed,
        )
        session.add(message)
        await session.flush()
        message_id = message.id
        session.add(
            MessageExtraction(
                message_id=message_id,
                is_issue=True,
                intent="new_issue",
                urgency="medium",
                confidence=0.9,
                language="bn",
            )
        )
        issue = Issue(ref_id="ISS-0001", title="Pani nai", status="new", source_message_id=message_id)
        session.add(issue)
        await session.commit()
        return issue.id


async def test_admin_resolve_requires_valid_key(db_session_factory):
    issue_id = await _seed_issue(db_session_factory)

    with _admin_client(admin_key="test-admin-key", resolution_notify=True) as client:
        assert client.post(f"/api/v1/issues/{issue_id}/resolve").status_code == 401
        assert client.post(
            f"/api/v1/issues/{issue_id}/resolve", headers={"X-Admin-Key": "wrong"}
        ).status_code == 401
        response = client.post(
            f"/api/v1/issues/{issue_id}/resolve", headers={"X-Admin-Key": "test-admin-key"}
        )
        assert response.status_code == 200
        assert response.json()["status"] == "resolved"

    with _admin_client(admin_key="", resolution_notify=True) as client:
        assert client.post(
            f"/api/v1/issues/{issue_id}/resolve", headers={"X-Admin-Key": "anything"}
        ).status_code == 503


async def test_admin_resolve_enqueues_resolution_notification_once(db_session_factory):
    issue_id = await _seed_issue(db_session_factory)

    with _admin_client(admin_key="test-admin-key", resolution_notify=True) as client:
        first = client.post(
            f"/api/v1/issues/{issue_id}/resolve", headers={"X-Admin-Key": "test-admin-key"}
        )
        assert first.status_code == 200
        second = client.post(
            f"/api/v1/issues/{issue_id}/resolve", headers={"X-Admin-Key": "test-admin-key"}
        )
        assert second.status_code == 200  # idempotent

    async with db_session_factory() as session:
        issue = await session.get(Issue, issue_id)
        assert issue.status == "resolved"
        assert issue.resolved_at is not None
        events = await session.scalar(
            select(func.count())
            .select_from(IssueStatusEvent)
            .where(IssueStatusEvent.issue_id == issue_id)
        )
        assert events == 1
        resolutions = await session.scalar(
            select(func.count())
            .select_from(OutboundMessage)
            .where(
                OutboundMessage.kind == OutboundKind.resolution.value,
                OutboundMessage.issue_id == issue_id,
            )
        )
        assert resolutions == 1
        outbound = await session.scalar(
            select(OutboundMessage).where(OutboundMessage.kind == OutboundKind.resolution.value)
        )
        assert outbound.text.startswith("\u0986\u09aa\u09a8\u09be\u09b0")  # Bangla "Apnar"
        assert "ISS-0001" in outbound.text
        jobs = await session.scalar(
            select(func.count())
            .select_from(BackgroundJob)
            .where(BackgroundJob.job_type == "send_outbound")
        )
        assert jobs == 1


async def test_admin_resolve_without_notify_only_records_status(db_session_factory):
    issue_id = await _seed_issue(db_session_factory)

    with _admin_client(admin_key="test-admin-key", resolution_notify=False) as client:
        response = client.post(
            f"/api/v1/issues/{issue_id}/resolve", headers={"X-Admin-Key": "test-admin-key"}
        )
        assert response.status_code == 200

    async with db_session_factory() as session:
        issue = await session.get(Issue, issue_id)
        assert issue.status == "resolved"
        assert issue.resolved_at is not None
        assert await session.scalar(select(func.count()).select_from(OutboundMessage)) == 0


async def test_ai_reported_resolved_creates_no_notification_or_issue(monkeypatch, db_session_factory):
    monkeypatch.setattr(
        "app.jobs.worker.get_settings",
        lambda: _enabled_settings(whatsapp_resolution_notify_enabled=True),
    )
    fake_ai = _FakeAI(_result(intent=Intent.reported_resolved))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake_ai)
    sender = _FakeSender()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: sender)

    message_id = await _seed_message_and_job(db_session_factory, text="thanks, issue ta fix hoye geche")
    await run_once(limit=5)

    async with db_session_factory() as session:
        # reported_resolved is not acknowledged, not auto-resolved, no issue row.
        assert await session.scalar(select(func.count()).select_from(OutboundMessage)) == 0
        issue = await session.scalar(select(Issue).where(Issue.source_message_id == message_id))
        assert issue is None
        message = await session.get(Message, message_id)
        assert message.processing_status == MessageStatus.processed