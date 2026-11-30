"""Provider-agnostic ingestion: durable, idempotent message + job persistence.

A message and its processing job are created in a single transaction:
a message is never committed without its corresponding job, and duplicate
webhook deliveries never create duplicate messages or jobs.
"""

import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BackgroundJob, JobStatus, Message, MessageStatus
from app.providers.base import InboundMessage

logger = logging.getLogger(__name__)

JOB_TYPE_PROCESS_MESSAGE = "process_message"


def _add_message(session: AsyncSession, event: InboundMessage) -> Message:
    message = Message(
        provider=event.provider,
        provider_message_id=event.provider_message_id,
        provider_account_id=event.provider_account_id,
        sender_id=event.sender_id,
        sender_name=event.sender_name,
        channel_id=event.channel_id,
        channel_type=event.channel_type,
        message_type=event.message_type,
        text=event.text,
        provider_timestamp=event.provider_timestamp,
        raw_payload=event.raw,
        processing_status=MessageStatus.queued,
    )
    session.add(message)
    return message


def _add_job(session: AsyncSession, message_id: int, max_attempts: int) -> BackgroundJob:
    job = BackgroundJob(
        job_type=JOB_TYPE_PROCESS_MESSAGE,
        payload={"message_id": message_id},
        status=JobStatus.queued,
        attempts=0,
        max_attempts=max_attempts,
    )
    session.add(job)
    return job


async def _insert_message_and_job(session: AsyncSession, event: InboundMessage, max_attempts: int) -> Message:
    message = _add_message(session, event)
    await session.flush()  # assign the message id
    _add_job(session, message.id, max_attempts)
    return message


async def ingest_events(session: AsyncSession, events: list[InboundMessage], max_attempts: int) -> dict[str, int]:
    """Persist each event with its job atomically and idempotently.

    Returns {"created", "duplicates", "skipped"} per incoming call.
    """
    created = 0
    duplicates = 0
    for event in events:
        try:
            async with session.begin():
                existing = await session.scalar(
                    select(Message.id).where(
                        Message.provider == event.provider,
                        Message.provider_message_id == event.provider_message_id,
                    )
                )
                if existing is not None:
                    duplicates += 1
                    continue
                try:
                    await _insert_message_and_job(session, event, max_attempts)
                    created += 1
                except IntegrityError:
                    # Concurrent duplicate: the unique constraint wins and the
                    # transaction (message + job) is rolled back together.
                    duplicates += 1
        except Exception:
            logger.exception("Failed to ingest message %s", event.provider_message_id)
            raise
    return {"created": created, "duplicates": duplicates, "skipped": 0}