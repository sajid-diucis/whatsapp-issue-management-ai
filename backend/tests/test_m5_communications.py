"""M5 communications: admin DM outbox, automated follow-up, worker integration."""

import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.ai.schemas import ExtractionResult, Intent, Urgency
from app.api.v1.endpoints.admin.communication import communication_block
from app.core.config import Settings
from app.jobs.worker import run_once
from app.models import (
    BackgroundJob,
    CommunicationMessage,
    ConversationContext,
    Evidence,
    Issue,
    IssueReport,
    JobStatus,
    Message,
    MessageExtraction,
    MessageStatus,
    OutboundKind,
    OutboundMessage,
    OutboundStatus,
    Reporter,
)
from app.providers.base import MediaDownload
from app.services import communications as comm_service
from app.services.reporters import upsert_reporter
from admin_helpers import create_admin

MEDIA_DIR = os.path.join(tempfile.gettempdir(), "m5_comm_media")


@pytest.fixture(autouse=True)
def _worker_uses_test_session_factory(db_session_factory, monkeypatch):
    import app.jobs.worker as worker

    monkeypatch.setattr(worker, "session_factory", db_session_factory)


@pytest.fixture(autouse=True)
def _clean_media_dir():
    os.makedirs(MEDIA_DIR, exist_ok=True)
    yield
    for f in os.listdir(MEDIA_DIR):
        os.remove(os.path.join(MEDIA_DIR, f))


def _settings(**overrides):
    base = dict(
        whatsapp_admin_dm_enabled=True,
        whatsapp_auto_followup_enabled=True,
        reporter_followup_max_per_issue=3,
        reporter_followup_cooldown_minutes=720,
        conversation_expiry_hours=72,
        media_storage_dir=MEDIA_DIR,
        job_max_attempts=3,
        whatsapp_ack_enabled=False,
        whatsapp_resolution_notify_enabled=False,
    )
    base.update(overrides)
    return Settings(**base)


async def _reporter(db_session, jid="8801711111111@c.us", name="Rahim"):
    return await upsert_reporter(db_session, sender_id=jid, sender_name=name)


async def _issue(db_session, reporter, ref="ISS-9100"):
    message = Message(
        provider="waha",
        provider_message_id="wamid.comm_src",
        sender_id=reporter.whatsapp_jid,
        channel_id="12025550123@g.us",
        channel_type="group",
        message_type="text",
        text="road broken",
        raw_payload={},
    )
    db_session.add(message)
    await db_session.flush()
    issue = Issue(ref_id=ref, title="Road damage", category="infrastructure", status="new", source_message_id=message.id)
    db_session.add(issue)
    await db_session.flush()
    db_session.add(
        IssueReport(issue_id=issue.id, message_id=message.id, reporter_id=reporter.whatsapp_jid, reporter_db_id=reporter.id)
    )
    await db_session.flush()
    return issue, message


# --- admin DM outbox ---


async def test_enqueue_admin_dm_creates_outbox_and_job(db_session, db_session_factory):
    reporter = await _reporter(db_session)
    issue, _ = await _issue(db_session, reporter)
    # Commit the seed first: SQLite locks on concurrent writers, and
    # create_admin opens its own session.
    await db_session.commit()
    admin = await create_admin(db_session_factory, "a@example.com", "TestPassword123!", role="admin")

    settings = _settings()
    outbound = await comm_service.enqueue_admin_dm(
        db_session, issue=issue, reporter=reporter, admin=admin, text="Hello, any update?", settings=settings
    )
    assert outbound is not None
    assert outbound.kind == OutboundKind.admin_dm.value
    assert outbound.channel_id == reporter.whatsapp_jid
    assert outbound.status == OutboundStatus.pending.value
    job = await db_session.scalar(
        select(BackgroundJob).where(BackgroundJob.payload["outbound_id"].as_integer() == outbound.id)
    )
    assert job is not None
    comm = await db_session.scalar(
        select(CommunicationMessage).where(CommunicationMessage.outbound_id == outbound.id)
    )
    assert comm is not None
    assert comm.direction == "outbound"
    assert comm.kind == "admin_dm"
    await db_session.commit()


async def test_enqueue_admin_dm_duplicate_suppressed(db_session, db_session_factory):
    reporter = await _reporter(db_session)
    issue, _ = await _issue(db_session, reporter)
    await db_session.commit()
    admin = await create_admin(db_session_factory, "a@example.com", "TestPassword123!", role="admin")
    settings = _settings()
    first = await comm_service.enqueue_admin_dm(
        db_session, issue=issue, reporter=reporter, admin=admin, text="Same question", settings=settings
    )
    second = await comm_service.enqueue_admin_dm(
        db_session, issue=issue, reporter=reporter, admin=admin, text="Same question", settings=settings
    )
    assert first is not None
    assert second is None
    await db_session.commit()
    count = await db_session.scalar(
        select(func.count()).select_from(OutboundMessage).where(OutboundMessage.kind == OutboundKind.admin_dm.value)
    )
    assert count == 1
    await db_session.commit()


async def test_enqueue_admin_dm_requires_private_jid(db_session, db_session_factory):
    from app.models import Reporter as ReporterModel

    reporter = ReporterModel(whatsapp_jid="12025550123@g.us", report_count=0)
    db_session.add(reporter)
    await db_session.flush()
    issue, _ = await _issue(db_session, reporter)
    await db_session.commit()
    admin = await create_admin(db_session_factory, "a@example.com", "TestPassword123!", role="admin")
    outbound = await comm_service.enqueue_admin_dm(
        db_session, issue=issue, reporter=reporter, admin=admin, text="Hi", settings=_settings()
    )
    assert outbound is None


# --- automated follow-up ---


async def test_followup_requires_missing_info(db_session, db_session_factory):
    reporter = await _reporter(db_session)
    issue, _ = await _issue(db_session, reporter)
    extraction = MessageExtraction(
        message_id=issue.source_message_id,
        provider="groq",
        schema_version=1,
        is_issue=True,
        intent="new_issue",
        urgency="medium",
        confidence=0.9,
        raw_response={},
    )
    outbound, context = await comm_service.enqueue_followup(
        db_session, issue=issue, reporter=reporter, extraction=extraction, settings=_settings()
    )
    assert outbound is None
    assert context is None
    await db_session.commit()


async def test_followup_queued_when_missing_info(db_session, db_session_factory):
    reporter = await _reporter(db_session)
    issue, _ = await _issue(db_session, reporter)
    extraction = MessageExtraction(
        message_id=issue.source_message_id,
        provider="groq",
        schema_version=1,
        is_issue=True,
        intent="new_issue",
        urgency="medium",
        confidence=0.9,
        missing_information="location",
        language="bn",
        raw_response={},
    )
    outbound, context = await comm_service.enqueue_followup(
        db_session, issue=issue, reporter=reporter, extraction=extraction, settings=_settings()
    )
    assert outbound is not None
    assert outbound.kind == OutboundKind.followup.value
    assert context is not None
    assert context.missing_information == "location"
    assert context.state == "WAITING_FOR_REPORTER"
    await db_session.commit()


async def test_followup_respects_existing_open_context(db_session, db_session_factory):
    reporter = await _reporter(db_session)
    issue, _ = await _issue(db_session, reporter)
    extraction = MessageExtraction(
        message_id=issue.source_message_id,
        provider="groq",
        schema_version=1,
        is_issue=True,
        intent="new_issue",
        urgency="medium",
        confidence=0.9,
        missing_information="location",
        language="bn",
        raw_response={},
    )
    settings = _settings()
    _, first_context = await comm_service.enqueue_followup(
        db_session, issue=issue, reporter=reporter, extraction=extraction, settings=settings
    )
    assert first_context is not None
    outbound, context = await comm_service.enqueue_followup(
        db_session, issue=issue, reporter=reporter, extraction=extraction, settings=settings
    )
    assert outbound is None
    assert context is None
    await db_session.commit()


async def test_followup_respects_per_issue_limit(db_session, db_session_factory):
    reporter = await _reporter(db_session)
    issue, _ = await _issue(db_session, reporter)
    settings = _settings(reporter_followup_max_per_issue=1)
    extraction = MessageExtraction(
        message_id=issue.source_message_id,
        provider="groq",
        schema_version=1,
        is_issue=True,
        intent="new_issue",
        urgency="medium",
        confidence=0.9,
        missing_information="location",
        language="bn",
        raw_response={},
    )
    first, context = await comm_service.enqueue_followup(
        db_session, issue=issue, reporter=reporter, extraction=extraction, settings=settings
    )
    assert first is not None
    # Reset the WAITING context so the limit itself is what blocks the second run.
    active = await db_session.scalar(
        select(ConversationContext).where(ConversationContext.reporter_id == reporter.id)
    )
    active.state = "COMPLETED"
    await db_session.flush()
    second, _ = await comm_service.enqueue_followup(
        db_session, issue=issue, reporter=reporter, extraction=extraction, settings=settings
    )
    assert second is None
    await db_session.commit()


def _ai_result():
    return ExtractionResult(
        is_issue=True,
        issue_title="Road damage",
        problem_description="road broken",
        category="infrastructure",
        location=None,
        urgency=Urgency.medium,
        intent=Intent.new_issue,
        confidence=0.9,
        missing_information="location",
        language="bn",
    )


class _FakeAI:
    name = "groq"

    def __init__(self, result):
        self.result = result

    def model_name(self):
        return "fake-model"

    async def extract(self, text):
        return self.result


class _FakeProvider:
    """Fake WhatsApp provider exposing both send and media download."""

    def __init__(self, media=None):
        self.media = media
        self.sent = []

    async def send_text(self, chat_id, text, *, reply_to=None):
        self.sent.append((chat_id, text))
        return "wamid.sent"

    async def download_media(self, source):
        return self.media


async def _seed_message(db_session_factory, *, provider_message_id, sender_id, channel_id, channel_type, message_type, text, raw_payload):
    async with db_session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id=provider_message_id,
            sender_id=sender_id,
            channel_id=channel_id,
            channel_type=channel_type,
            message_type=message_type,
            text=text,
            raw_payload=raw_payload,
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


async def test_worker_creates_reporter_and_followup_for_group_report(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", lambda: _settings())
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: _FakeAI(_ai_result()))
    provider = _FakeProvider()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: provider)

    message_id = await _seed_message(
        db_session_factory,
        provider_message_id="wamid.m5grp1",
        sender_id="8801711111111@c.us",
        channel_id="12025550123@g.us",
        channel_type="group",
        message_type="text",
        text="road broken near the bridge",
        raw_payload={"type": "text"},
    )

    processed = await run_once(limit=10)
    assert processed >= 2  # process_message + followup send_outbound

    async with db_session_factory() as session:
        reporter = await session.scalar(
            select(Reporter).where(Reporter.whatsapp_jid == "8801711111111@c.us")
        )
        assert reporter is not None
        assert reporter.report_count == 1

        issue = await session.scalar(
            select(Issue).where(Issue.source_message_id == message_id)
        )
        assert issue is not None

        followup = await session.scalar(
            select(OutboundMessage).where(OutboundMessage.kind == OutboundKind.followup.value)
        )
        assert followup is not None
        assert followup.status == OutboundStatus.sent.value
        assert "location" in followup.text.lower() or "Location" in followup.text
        context = await session.scalar(select(ConversationContext))
        assert context is not None
        assert context.issue_id == issue.id

    assert any(chat == "8801711111111@c.us" for chat, _ in provider.sent)


async def test_worker_followup_disabled_by_default(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", lambda: _settings(whatsapp_auto_followup_enabled=False))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: _FakeAI(_ai_result()))
    provider = _FakeProvider()
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: provider)

    await _seed_message(
        db_session_factory,
        provider_message_id="wamid.m5grp2",
        sender_id="8801711111111@c.us",
        channel_id="12025550123@g.us",
        channel_type="group",
        message_type="text",
        text="road broken near the bridge",
        raw_payload={"type": "text"},
    )
    await run_once(limit=10)

    async with db_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(OutboundMessage)) == 0
        assert await session.scalar(select(func.count()).select_from(ConversationContext)) == 0


async def test_worker_media_message_stores_evidence(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", lambda: _settings(whatsapp_auto_followup_enabled=False))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: _FakeAI(_ai_result()))
    provider = _FakeProvider(media=MediaDownload(content=b"image-bytes", mime_type="image/jpeg", filename="road.jpg"))
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: provider)

    message_id = await _seed_message(
        db_session_factory,
        provider_message_id="wamid.m5media1",
        sender_id="8801711111111@c.us",
        channel_id="12025550123@g.us",
        channel_type="group",
        message_type="media",
        text="road broken",
        raw_payload={"type": "media", "media": {"url": "http://waha:3000/api/m1/media"}},
    )

    processed = await run_once(limit=10)
    assert processed >= 2  # process_message + process_evidence

    async with db_session_factory() as session:
        evidence = await session.scalar(
            select(Evidence).where(Evidence.provider_message_id == "wamid.m5media1")
        )
        assert evidence is not None
        assert evidence.mime_type == "image/jpeg"
        assert evidence.file_size == len(b"image-bytes")
        issue = await session.scalar(select(Issue).where(Issue.source_message_id == message_id))
        assert issue is not None
        assert evidence.issue_id == issue.id


async def test_worker_m5_steps_idempotent_under_duplicate_jobs(monkeypatch, db_session_factory):
    monkeypatch.setattr("app.jobs.worker.get_settings", lambda: _settings(whatsapp_auto_followup_enabled=False))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: _FakeAI(_ai_result()))
    provider = _FakeProvider(media=MediaDownload(content=b"image", mime_type="image/png"))
    monkeypatch.setattr("app.jobs.worker.get_whatsapp_provider", lambda name, settings: provider)

    message_id = await _seed_message(
        db_session_factory,
        provider_message_id="wamid.m5dup1",
        sender_id="8801711111111@c.us",
        channel_id="12025550123@g.us",
        channel_type="group",
        message_type="media",
        text="road broken",
        raw_payload={"type": "media", "media": {"url": "http://waha:3000/api/m1/media"}},
    )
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

    await run_once(limit=10)
    await run_once(limit=10)

    async with db_session_factory() as session:
        reporter = await session.scalar(
            select(Reporter).where(Reporter.whatsapp_jid == "8801711111111@c.us")
        )
        assert reporter.report_count == 1
        assert await session.scalar(select(func.count()).select_from(Evidence)) == 1
        comm_count = await session.scalar(select(func.count()).select_from(CommunicationMessage))
        assert comm_count == 1


# --- Reporter conversation history window (recent first, full on demand) ---


async def test_communication_block_recent_window_then_full(db_session, db_session_factory):
    reporter = await _reporter(db_session)
    issue, _ = await _issue(db_session, reporter)
    now = datetime.now(timezone.utc)
    await db_session.flush()
    db_session.add_all(
        [
            CommunicationMessage(
                issue_id=issue.id,
                reporter_id=reporter.id,
                direction="inbound",
                kind="report",
                text="recent message",
                provider="waha",
                provider_message_id="wamid.win1",
                created_at=now,
            ),
            CommunicationMessage(
                issue_id=issue.id,
                reporter_id=reporter.id,
                direction="inbound",
                kind="report",
                text="old message",
                provider="waha",
                provider_message_id="wamid.win2",
                created_at=now - timedelta(hours=2),
            ),
        ]
    )
    await db_session.commit()

    recent = await communication_block(db_session, issue, window_minutes=10)
    assert [row["text"] for row in recent] == ["recent message"]

    full = await communication_block(db_session, issue, window_minutes=0)
    assert {row["text"] for row in full} == {"recent message", "old message"}


def test_communication_endpoint_window(client, db_session_factory):
    from admin_helpers import ADMIN_PASSWORD, create_admin, run_async

    run_async(create_admin(db_session_factory, "viewer@example.com", ADMIN_PASSWORD, role="viewer"))
    login = client.post(
        "/api/v1/admin/auth/login",
        json={"email": "viewer@example.com", "password": ADMIN_PASSWORD},
    )
    assert login.status_code == 200

    async def _seed():
        from app.models import Issue, IssueReport, Message, Reporter

        async with db_session_factory() as session:
            reporter = Reporter(
                whatsapp_jid="8801711111111@c.us",
                profile_name="Rahim",
                phone_normalized="8801711111111",
            )
            session.add(reporter)
            await session.flush()
            source = Message(
                provider="waha",
                provider_message_id="wamid.win_src",
                sender_id="8801711111111@c.us",
                channel_id="12025550123@g.us",
                channel_type="group",
                message_type="text",
                text="road broken",
                raw_payload={},
            )
            session.add(source)
            await session.flush()
            issue = Issue(
                ref_id="ISS-WIN-1",
                title="Road damage",
                category="infrastructure",
                status="new",
                source_message_id=source.id,
            )
            session.add(issue)
            await session.flush()
            session.add(IssueReport(issue_id=issue.id, message_id=source.id, reporter_id=reporter.whatsapp_jid, reporter_db_id=reporter.id))
            now = datetime.now(timezone.utc)
            session.add_all(
                [
                    CommunicationMessage(
                        issue_id=issue.id, reporter_id=reporter.id, direction="inbound", kind="report",
                        text="recent", provider="waha", provider_message_id="wamid.win_e1", created_at=now,
                    ),
                    CommunicationMessage(
                        issue_id=issue.id, reporter_id=reporter.id, direction="inbound", kind="report",
                        text="old", provider="waha", provider_message_id="wamid.win_e2",
                        created_at=now - timedelta(hours=2),
                    ),
                ]
            )
            await session.commit()
            return issue.id

    issue_id = run_async(_seed())

    recent = client.get(f"/api/v1/admin/issues/{issue_id}/communication")
    assert recent.status_code == 200
    assert [row["text"] for row in recent.json()["items"]] == ["recent"]

    full = client.get(f"/api/v1/admin/issues/{issue_id}/communication?window_minutes=0")
    assert full.status_code == 200
    assert {row["text"] for row in full.json()["items"]} == {"recent", "old"}
