"""Ingestion service tests: durability, idempotency, atomicity."""

import pytest

from app.ingestion.service import ingest_events
from app.models import BackgroundJob, JobStatus, Message, MessageStatus
from app.providers.base import InboundMessage
from sqlalchemy import select

EVENT = InboundMessage(
    provider="meta_cloud_api",
    provider_message_id="wamid.abc123",
    provider_account_id="123456789",
    sender_id="919000000001",
    channel_id="919000000001",
    channel_type="private",
    message_type="text",
    text="The lift is broken",
    raw={"type": "text"},
)


async def _counts(session):
    messages = await session.scalar(select(Message.id).where(Message.provider_message_id == "wamid.abc123"))
    jobs = await session.scalar(select(BackgroundJob.id).where(BackgroundJob.job_type == "process_message"))
    return messages, jobs


async def test_message_and_job_created_atomically(db_session, db_session_factory):
    counts = await ingest_events(db_session, [EVENT], max_attempts=3)
    assert counts == {"created": 1, "duplicates": 0, "skipped": 0}

    async with db_session_factory() as session:
        message = await session.scalar(
            select(Message).where(Message.provider_message_id == "wamid.abc123")
        )
        assert message is not None
        assert message.provider == "meta_cloud_api"
        assert message.sender_id == "919000000001"
        assert message.text == "The lift is broken"
        assert message.processing_status == MessageStatus.queued
        assert message.raw_payload == {"type": "text"}

        job = await session.scalar(
            select(BackgroundJob).where(BackgroundJob.payload["message_id"].as_integer() == message.id)
        )
        assert job is not None
        assert job.job_type == "process_message"
        assert job.status == JobStatus.queued
        assert job.attempts == 0
        assert job.max_attempts == 3


async def test_duplicate_delivery_is_idempotent(db_session, db_session_factory):
    first = await ingest_events(db_session, [EVENT], max_attempts=3)
    second = await ingest_events(db_session, [EVENT], max_attempts=3)
    assert first["created"] == 1
    assert second == {"created": 0, "duplicates": 1, "skipped": 0}

    async with db_session_factory() as session:
        message_count = await session.scalar(select(Message.id).where(Message.provider == "meta_cloud_api"))
        job_count = await session.scalar(select(BackgroundJob.id).where(BackgroundJob.job_type == "process_message"))
        assert message_count is not None
        assert job_count is not None


async def test_empty_event_list_is_noop(db_session):
    counts = await ingest_events(db_session, [], max_attempts=3)
    assert counts == {"created": 0, "duplicates": 0, "skipped": 0}


async def test_transaction_rolls_back_when_job_creation_fails(db_session, db_session_factory, monkeypatch):
    import app.ingestion.service as service

    def boom_job(session, message_id, max_attempts):
        raise RuntimeError("job insert failed")

    monkeypatch.setattr(service, "_add_job", boom_job)

    with pytest.raises(RuntimeError):
        await ingest_events(db_session, [EVENT], max_attempts=3)

    async with db_session_factory() as session:
        message_count = await session.scalar(
            select(Message.id).where(Message.provider_message_id == "wamid.abc123")
        )
        job_count = await session.scalar(select(BackgroundJob.id))
        assert message_count is None  # message must not survive a failed transaction
        assert job_count is None