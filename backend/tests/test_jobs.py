"""Job queue tests: backoff, claiming, retries, dead-lettering, worker."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from sqlalchemy import select

from app.jobs.queue import backoff_delay, claim_next_job, complete_job, fail_job
from app.jobs.worker import run_once
from app.models import BackgroundJob, JobStatus, Message, MessageStatus

from conftest import postgres_required


@pytest.fixture(autouse=True)
def _worker_uses_test_session_factory(db_session_factory, monkeypatch):
    """Route the worker to the NullPool test engine.

    The module-level app engine pools asyncpg connections per event loop; with
    pytest-asyncio function-scoped loops those pooled connections are reused
    across closed loops and raise "Event loop is closed". The test engine uses
    NullPool, so the worker opens/closes connections within each test's loop.
    """
    import app.jobs.worker as worker

    monkeypatch.setattr(worker, "session_factory", db_session_factory)


def _now():
    return datetime.now(timezone.utc)


async def _create_job(session, job_type="process_message", max_attempts=2, available_at=None, payload=None):
    job = BackgroundJob(
        job_type=job_type,
        payload=payload or {},
        status=JobStatus.queued,
        attempts=0,
        max_attempts=max_attempts,
        available_at=available_at or _now(),
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job


# --- backoff formula ---


def test_backoff_delay_is_exponential_and_capped():
    assert backoff_delay(1, 2.0, 300.0) == 2.0
    assert backoff_delay(2, 2.0, 300.0) == 4.0
    assert backoff_delay(3, 2.0, 300.0) == 8.0
    assert backoff_delay(10, 2.0, 300.0) == 300.0  # capped


# --- claiming ---


async def test_claim_marks_job_running_and_increments_attempts(db_session_factory):
    async with db_session_factory() as session:
        job = await _create_job(session)

    async with db_session_factory() as session:
        claimed = await claim_next_job(session)
        assert claimed is not None
        assert claimed.id == job.id
        assert claimed.status == JobStatus.running
        assert claimed.attempts == 1
        assert claimed.locked_at is not None


async def test_claim_none_when_queue_empty(db_session_factory):
    async with db_session_factory() as session:
        assert await claim_next_job(session) is None


async def test_claim_none_before_available_at(db_session_factory):
    async with db_session_factory() as session:
        await _create_job(session, available_at=_now() + timedelta(hours=1))
    async with db_session_factory() as session:
        assert await claim_next_job(session) is None


async def test_complete_job_marks_done(db_session_factory):
    async with db_session_factory() as session:
        job = await _create_job(session)
    async with db_session_factory() as session:
        claimed = await claim_next_job(session)
        await complete_job(session, claimed)
    async with db_session_factory() as session:
        refreshed = await session.get(BackgroundJob, job.id)
        assert refreshed.status == JobStatus.done
        assert refreshed.locked_at is None
        assert refreshed.attempts == 1


# --- retries and dead-lettering ---


async def test_failed_job_requeues_with_backoff(db_session_factory):
    async with db_session_factory() as session:
        job = await _create_job(session, max_attempts=3)

    async with db_session_factory() as session:
        claimed = await claim_next_job(session)
        before = _now()
        await fail_job(session, claimed, "boom", base_seconds=2.0, max_seconds=300.0)

    async with db_session_factory() as session:
        refreshed = await session.get(BackgroundJob, job.id)
        assert refreshed.status == JobStatus.queued
        assert refreshed.attempts == 1
        assert refreshed.locked_at is None
        assert refreshed.last_error == "boom"
        available_at = refreshed.available_at.replace(tzinfo=timezone.utc)  # SQLite drops tz info
        delay = (available_at - before).total_seconds()
        assert 1.5 <= delay <= 2.5  # backoff_delay(1, 2.0) == 2.0


async def test_retry_then_permanent_failure(db_session_factory):
    async with db_session_factory() as session:
        job = await _create_job(session, max_attempts=2)

    # Attempt 1 -> transient failure -> requeued with a 0.05s backoff.
    async with db_session_factory() as session:
        claimed = await claim_next_job(session)
        assert claimed is not None
        await fail_job(session, claimed, "first failure", base_seconds=0.05, max_seconds=0.2)

    await asyncio.sleep(0.1)

    # Attempt 2 -> failure now exhausts max_attempts -> dead-lettered.
    async with db_session_factory() as session:
        claimed = await claim_next_job(session)
        assert claimed is not None
        assert claimed.attempts == 2
        await fail_job(session, claimed, "second failure", base_seconds=0.05, max_seconds=0.2)

    async with db_session_factory() as session:
        refreshed = await session.get(BackgroundJob, job.id)
        assert refreshed.status == JobStatus.failed
        assert refreshed.last_error == "second failure"
        assert refreshed.locked_at is None


async def test_failed_job_not_reclaimed(db_session_factory):
    async with db_session_factory() as session:
        job = await _create_job(session, max_attempts=1)
    async with db_session_factory() as session:
        claimed = await claim_next_job(session)
        await fail_job(session, claimed, "boom", base_seconds=2.0, max_seconds=300.0)
    async with db_session_factory() as session:
        refreshed = await session.get(BackgroundJob, job.id)
        assert refreshed.status == JobStatus.failed
        assert await claim_next_job(session) is None


# --- concurrency (PostgreSQL only) ---


@postgres_required()
async def test_concurrent_claiming_returns_distinct_jobs(db_session_factory):
    async with db_session_factory() as session:
        for index in range(5):
            await _create_job(session, payload={"index": index})

    async def _claim():
        async with db_session_factory() as session:
            job = await claim_next_job(session)
            return job.id if job is not None else None

    results = await asyncio.gather(*[_claim() for _ in range(5)])
    ids = [job_id for job_id in results if job_id is not None]
    assert len(ids) == 5
    assert len(set(ids)) == 5  # each concurrent claim got a distinct job


# --- placeholder worker ---


async def test_worker_processes_message_job(db_session_factory):
    async with db_session_factory() as session:
        message = Message(
            provider="meta_cloud_api",
            provider_message_id="wamid.worker1",
            sender_id="919000000001",
            channel_id="919000000001",
            message_type="text",
            text="hello",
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
                max_attempts=2,
            )
        )
        await session.commit()

    processed = await run_once(limit=5)
    assert processed == 1

    async with db_session_factory() as session:
        message = await session.get(Message, message_id)
        assert message.processing_status == MessageStatus.processed
        job = await session.scalar(select(BackgroundJob).where(BackgroundJob.job_type == "process_message"))
        assert job.status == JobStatus.done


async def test_worker_refuses_unknown_job_type(db_session_factory):
    async with db_session_factory() as session:
        job = await _create_job(session, job_type="unknown_job_type", max_attempts=1)

    processed = await run_once(limit=5)
    assert processed == 0

    async with db_session_factory() as session:
        refreshed = await session.get(BackgroundJob, job.id)
        assert refreshed.status == JobStatus.failed
        assert "unsupported job type" in refreshed.last_error