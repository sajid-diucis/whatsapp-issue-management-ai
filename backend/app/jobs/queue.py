"""Database-backed job queue: safe claiming, retries, and backoff.

PostgreSQL locking (FOR UPDATE SKIP LOCKED) is used when available so that
concurrent workers claim distinct jobs. On other dialects the lock clause is
omitted (single-process/testing only).
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BackgroundJob, JobStatus

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def backoff_delay(attempt: int, base_seconds: float, max_seconds: float) -> float:
    """Exponential backoff: base * 2^(attempt-1), capped at max_seconds."""
    return min(base_seconds * (2 ** (attempt - 1)), max_seconds)


def _claim_statement():
    stmt = (
        select(BackgroundJob)
        .where(BackgroundJob.status == JobStatus.queued, BackgroundJob.available_at <= _now())
        .order_by(BackgroundJob.available_at, BackgroundJob.id)
        .limit(1)
    )
    return stmt


async def claim_next_job(session: AsyncSession) -> BackgroundJob | None:
    """Claim one queued job atomically and increment its attempt count."""
    stmt = _claim_statement()
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    job = await session.scalar(stmt)
    if job is None:
        return None

    job.status = JobStatus.running
    job.attempts += 1
    job.locked_at = _now()
    await session.commit()
    logger.info("Claimed job %s (%s, attempt %s)", job.id, job.job_type, job.attempts)
    return job


async def complete_job(session: AsyncSession, job: BackgroundJob) -> None:
    """Mark a claimed job as done."""
    job.status = JobStatus.done
    job.locked_at = None
    await session.commit()


async def fail_job(
    session: AsyncSession,
    job: BackgroundJob,
    error: Exception | str,
    base_seconds: float,
    max_seconds: float,
    permanent: bool = False,
) -> None:
    """Record a failure; requeue with backoff or dead-letter when exhausted.

    Pass ``permanent=True`` for errors where retrying cannot help (e.g. a bad
    API key or invalid AI response): the job dead-letters immediately.
    """
    job.last_error = str(error)[:2000]
    job.locked_at = None
    if permanent or job.attempts >= job.max_attempts:
        job.status = JobStatus.failed
        logger.error("Job %s permanently failed after %s attempts", job.id, job.attempts)
    else:
        job.status = JobStatus.queued
        job.available_at = _now() + timedelta(seconds=backoff_delay(job.attempts, base_seconds, max_seconds))
        logger.warning("Job %s will retry (attempt %s/%s)", job.id, job.attempts, job.max_attempts)
    await session.commit()