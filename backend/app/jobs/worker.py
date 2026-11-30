"""Background worker: safe job claiming plus the extraction and outbound pipelines.

Per ``process_message`` job:
  1. load the original message
  2. deterministic noise filter (cheap rules, no AI)
  3. relevant messages go to the AI provider (Groq) for structured extraction
  4. the extraction result is persisted on ``message_extractions`` and a
     persistent issue record is created for genuine ``new_issue`` reports
  5. the message is marked processed and the job completed
  6. when outbound acknowledgements are enabled, a genuine report enqueues an
     ``ack`` outbox row plus a ``send_outbound`` job (atomic with completion)

Per ``send_outbound`` job: deliver one queued outbound notification (ack or
resolution) through the configured provider, then mark it sent/failed.

Failure handling:
- transient errors (timeout, rate limit, 5xx) requeue the job with backoff
- permanent errors (bad key, invalid AI output, unsupported send) dead-letter
- a message is never marked ``processed`` unless its extraction was persisted
- duplicate ``process_message`` jobs for the same message are idempotent
  (unique ``message_id`` on ``message_extractions``)
- outbound rows are deduplicated by partial unique indexes plus an explicit
  pre-check, so retries cannot send duplicate acknowledgements/notifications
"""

import asyncio
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.ai import get_ai_provider, is_noise
from app.ai.base import NonRetryableAIError
from app.ai.schemas import ExtractionResult, Intent
from app.core.config import get_settings
from app.core.database import session_factory
from app.jobs.queue import claim_next_job, complete_job, fail_job
from app.models import (
    BackgroundJob,
    Issue,
    Reporter,
    JobStatus,
    Message,
    MessageExtraction,
    MessageStatus,
    OutboundMessage,
    OutboundStatus,
)
from app.notifications.service import (
    JOB_TYPE_SEND_OUTBOUND,
    enqueue_acknowledgement,
    resolve_issue_link,
    should_acknowledge,
)
from app.dedup import DEDUP_INTENTS, find_duplicate_issue
from app.providers import get_whatsapp_provider
from app.providers.base import NonRetryableProviderError
from app.services import (
    communications as communications_service,
    crh,
    evidence as evidence_service,
    reporters as reporters_service,
)

logger = logging.getLogger(__name__)

JOB_TYPE_PROCESS_EVIDENCE = "process_evidence"

KNOWN_JOB_TYPES = {"process_message", JOB_TYPE_SEND_OUTBOUND, JOB_TYPE_PROCESS_EVIDENCE}

MAX_ERROR_LENGTH = 2000


def _extraction_from_result(
    message_id: int, provider, result: ExtractionResult, schema_version: int
) -> MessageExtraction:
    """Build the ORM row for an AI extraction result."""
    return MessageExtraction(
        message_id=message_id,
        provider=provider.name,
        model=provider.model_name() if hasattr(provider, "model_name") else None,
        schema_version=schema_version,
        is_issue=result.is_issue,
        issue_title=result.issue_title,
        problem_description=result.problem_description,
        category=result.category,
        location=result.location,
        urgency=result.urgency.value,
        intent=result.intent.value,
        confidence=result.confidence,
        missing_information=result.missing_information,
        language=result.language,
        raw_response=result.model_dump(mode="json"),
    )


def _extraction_for_noise(message_id: int, schema_version: int) -> MessageExtraction:
    """Rule-based record for messages the deterministic filter rejected."""
    return MessageExtraction(
        message_id=message_id,
        provider=None,
        model=None,
        schema_version=schema_version,
        is_issue=False,
        intent="unrelated",
        urgency="unknown",
        confidence=None,
        raw_response=None,
    )


async def _read_message_text(message_id: int) -> str | None:
    """Return the message text, or None when the message is already processed."""
    async with session_factory() as session:
        message = await session.get(Message, message_id)
        if message is None:
            raise RuntimeError(f"message {message_id} not found")
        if message.processing_status == MessageStatus.processed:
            return None
        return message.text or ""


async def _persist_extraction(
    message_id: int, extraction: MessageExtraction, duplicate_issue: Issue | None = None, settings=None
) -> None:
    """Persist the extraction (and issue record) and mark the message processed.

    Extraction, issue creation, and the message status change are committed in
    one transaction so a genuine report can never exist without its record.
    """
    if settings is None:
        settings = get_settings()
    async with session_factory() as session:
        message = await session.get(Message, message_id)
        if message is None:
            raise RuntimeError(f"message {message_id} not found")
        if message.processing_status == MessageStatus.processed:
            return
        try:
            session.add(extraction)
            message.processing_status = MessageStatus.processed
            message.error_info = None
            if extraction.is_issue:
                await resolve_issue_link(
                    session,
                    message=message,
                    extraction=extraction,
                    duplicate_issue=duplicate_issue,
                    settings=settings,
                )
            await session.commit()
        except IntegrityError:
            # A duplicate job persisted the extraction first (unique message_id).
            await session.rollback()
            message = await session.get(Message, message_id)
            if message is not None:
                message.processing_status = MessageStatus.processed
                message.error_info = None
                await session.commit()


async def _process_message_job(message_id: int) -> None:
    settings = get_settings()
    provider = get_ai_provider()

    text = await _read_message_text(message_id)
    if text is None:
        return  # already processed (duplicate job)

    if is_noise(text):
        await _persist_extraction(
            message_id, _extraction_for_noise(message_id, settings.extraction_schema_version)
        )
        return

    result = await provider.extract(text)
    duplicate_issue = None
    if result.is_issue and result.intent.value in DEDUP_INTENTS:
        try:
            duplicate_issue = await find_duplicate_issue(
                extraction=result,
                settings=settings,
                provider=provider,
                session_factory=session_factory,
            )
        except Exception:  # noqa: BLE001 - dedup is best-effort, never blocks ingestion
            logger.exception("Duplicate detection failed; creating a new issue")
    await _persist_extraction(
        message_id,
        _extraction_from_result(message_id, provider, result, settings.extraction_schema_version),
        duplicate_issue=duplicate_issue,
        settings=settings,
    )


async def _maybe_m5_steps(session, job: BackgroundJob) -> None:
    """M5 side effects for one processed message (reporter, CRH, evidence).

    Runs in a savepoint of the worker session, so a failure only rolls the
    M5 block back and the job retries. The whole block is idempotent per
    message (guarded by the communication timeline row), so retries and
    duplicate jobs never double-count reporters or double-queue evidence.

    Order matters: the reporter is upserted before any linking, private
    replies are resolved through CRH context, media messages enqueue the
    evidence download job, and a group report missing facts may trigger an
    automated private follow-up (all gated by configuration flags).
    """
    settings = get_settings()
    message_id = (job.payload or {}).get("message_id")
    if not message_id:
        return
    async with session.begin_nested():
        message = await session.get(Message, int(message_id))
        if message is None:
            return
        # Idempotency gate: M5 steps for this message already ran.
        if await communications_service._comm_exists_for_message(session, message.id):
            return

        reporter = None
        if message.sender_id:
            reporter = await reporters_service.upsert_reporter(
                session,
                sender_id=message.sender_id,
                sender_name=message.sender_name,
                channel_id=message.channel_id,
                channel_type=message.channel_type,
            )
            if reporter is not None:
                await reporters_service.link_reporter_to_reports(
                    session, message_id=message.id, reporter=reporter
                )

        extraction = await session.scalar(
            select(MessageExtraction).where(MessageExtraction.message_id == message.id)
        )

        # Context-aware handling of private replies first (creates its own
        # timeline row), so the generic record below stays single-row.
        if message.channel_type == "private" and reporter is not None:
            await crh.handle_private_reply(
                session, message=message, reporter=reporter, extraction=extraction
            )

        issue = None
        if extraction is not None:
            # Every processed message gets a timeline row (idempotency gate
            # for this whole block). Non-issue messages are recorded as notes.
            if extraction.is_issue:
                issue = await communications_service.issue_for_message(session, message.id)
            await communications_service.record_inbound(
                session,
                message=message,
                issue_id=issue.id if issue else None,
                reporter=reporter,
                kind="report" if extraction.is_issue else "note",
            )

        # Media messages enqueue an evidence download job for this worker loop.
        if message.message_type == "media":
            source = evidence_service.media_source_from_payload(message)
            if source:
                session.add(
                    BackgroundJob(
                        job_type=JOB_TYPE_PROCESS_EVIDENCE,
                        payload={"message_id": message.id, "source": source},
                        status=JobStatus.queued.value,
                        attempts=0,
                        max_attempts=settings.job_max_attempts,
                    )
                )

        # Automated private follow-up when a group report is missing facts.
        if (
            issue is not None
            and reporter is not None
            and message.channel_type == "group"
            and extraction is not None
        ):
            await communications_service.enqueue_followup(
                session,
                issue=issue,
                reporter=reporter,
                extraction=extraction,
                settings=settings,
            )

        # Evidence backfill: media the reporter uploaded within the configured
        # window BEFORE a genuine report is attached to the issue as evidence.
        # Time-window rule, so no caption is required on the images.
        if issue is not None:
            await evidence_service.link_recent_media(
                session,
                issue=issue,
                report_message=message,
                window_minutes=settings.evidence_window_minutes,
                max_attempts=settings.job_max_attempts,
            )


async def _maybe_acknowledge(session, job: BackgroundJob) -> None:
    """Queue an acknowledgement outbox row for a genuinely processed report.

    Runs inside a savepoint of the worker session: if it fails, only the
    acknowledgement attempt is rolled back and the job retries; on success the
    outbound row and its ``send_outbound`` job are committed atomically with
    the job completion by ``complete_job``.
    """
    settings = get_settings()
    if not settings.whatsapp_ack_enabled:
        return
    message_id = (job.payload or {}).get("message_id")
    if not message_id:
        return
    async with session.begin_nested():
        message = await session.get(Message, int(message_id))
        if message is None or message.processing_status != MessageStatus.processed:
            return
        extraction = await session.scalar(
            select(MessageExtraction).where(MessageExtraction.message_id == message.id)
        )
        if extraction is None or not should_acknowledge(extraction, settings):
            return
        await enqueue_acknowledgement(session, message=message, extraction=extraction, settings=settings)


async def _process_evidence_job(session, job: BackgroundJob) -> None:
    """Download one media attachment and store it as issue evidence (M5).

    Uses the WAHA media URL captured in the inbound raw payload. A 404
    (media expired/deleted) is final - the job completes without evidence;
    transient download failures requeue through the normal job machinery.
    """
    settings = get_settings()
    payload = job.payload or {}
    message_id = payload.get("message_id")
    source = payload.get("source")
    if not message_id or not source:
        raise ValueError("process_evidence job missing message_id/source")
    message = await session.get(Message, int(message_id))
    if message is None:
        raise ValueError(f"message {message_id} not found")
    provider = get_whatsapp_provider(message.provider or "waha", settings)
    media = await provider.download_media(source)
    if media is None:
        logger.info("Media for message %s is no longer available; skipping", message_id)
        return
    reporter = await reporters_service.get_reporter_by_jid(session, message.sender_id)
    # Backfilled jobs carry the target issue id (media sent before the report);
    # otherwise fall back to the media message's own report link.
    issue = None
    if payload.get("issue_id") is not None:
        issue = await session.get(Issue, int(payload["issue_id"]))
    if issue is None:
        issue = await communications_service.issue_for_message(session, message.id)
    await evidence_service.store_evidence(
        session,
        provider=message.provider,
        provider_message_id=message.provider_message_id,
        media=media,
        source="group" if message.channel_type == "group" else "private",
        message_id=message.id,
        reporter_id=reporter.id if reporter else None,
        issue_id=issue.id if issue else None,
        settings=settings,
    )
    await session.flush()


async def _send_outbound_job(session, outbound_id: int) -> None:
    """Deliver one queued outbound notification through the configured provider.

    The status update is committed together with the job completion, so a
    transient send failure simply requeues the job while the outbound row stays
    pending. Only an authorized admin resolution or a genuine extraction can
    have created the row.
    """
    settings = get_settings()
    outbound = await session.get(OutboundMessage, outbound_id)
    if outbound is None:
        raise ValueError(f"outbound message {outbound_id} not found")
    if outbound.status == OutboundStatus.sent.value:
        return
    provider = get_whatsapp_provider(outbound.provider or "waha", settings)
    logger.info("Sending outbound %s (%s) to %s", outbound.id, outbound.kind, outbound.channel_id)
    provider_message_id = await provider.send_text(
        chat_id=outbound.channel_id,
        text=outbound.text,
        reply_to=outbound.reply_to,
    )
    outbound.status = OutboundStatus.sent.value
    outbound.provider_message_id = provider_message_id
    outbound.sent_at = datetime.now(timezone.utc)
    outbound.error_info = None


async def _handle_job(session, job: BackgroundJob) -> None:
    if job.job_type == "process_message":
        message_id = (job.payload or {}).get("message_id")
        if not message_id:
            raise ValueError("process_message job missing message_id")
        await _process_message_job(int(message_id))
        return
    if job.job_type == JOB_TYPE_SEND_OUTBOUND:
        outbound_id = (job.payload or {}).get("outbound_id")
        if not outbound_id:
            raise ValueError("send_outbound job missing outbound_id")
        await _send_outbound_job(session, int(outbound_id))
        return
    if job.job_type == JOB_TYPE_PROCESS_EVIDENCE:
        await _process_evidence_job(session, job)
        return
    raise ValueError(f"unsupported job type: {job.job_type}")


async def _mark_message_failed(session, job: BackgroundJob, error: Exception | str) -> None:
    """Flag the source message as failed so it is never silently lost."""
    message_id = (job.payload or {}).get("message_id")
    if not message_id:
        return
    message = await session.get(Message, int(message_id))
    if message is None:
        return
    message.processing_status = MessageStatus.failed
    message.error_info = str(error)[:MAX_ERROR_LENGTH]
    await session.commit()


async def _mark_outbound_failed(session, job: BackgroundJob, error: Exception | str) -> None:
    """Dead-letter a permanently failing outbound notification."""
    outbound_id = (job.payload or {}).get("outbound_id")
    if not outbound_id:
        return
    outbound = await session.get(OutboundMessage, int(outbound_id))
    if outbound is None or outbound.status == OutboundStatus.sent.value:
        return
    outbound.status = OutboundStatus.failed.value
    outbound.error_info = str(error)[:MAX_ERROR_LENGTH]
    await session.commit()


async def run_once(limit: int = 10) -> int:
    """Claim and process up to `limit` jobs. Returns how many completed."""
    settings = get_settings()
    processed = 0
    async with session_factory() as session:
        for _ in range(limit):
            job = await claim_next_job(session)
            if job is None:
                break
            try:
                await _handle_job(session, job)
                if job.job_type == "process_message":
                    await _maybe_acknowledge(session, job)
                    await _maybe_m5_steps(session, job)
                await complete_job(session, job)
                processed += 1
                logger.info("Job %s completed", job.id)
            except Exception as exc:  # noqa: BLE001 - worker must survive failures
                permanent = isinstance(exc, (NonRetryableAIError, NonRetryableProviderError))
                if permanent:
                    logger.error("Job %s failed permanently: %s", job.id, exc)
                else:
                    logger.exception("Job %s failed", job.id)
                await fail_job(
                    session,
                    job,
                    exc,
                    settings.job_backoff_base_seconds,
                    settings.job_backoff_max_seconds,
                    permanent=permanent,
                )
                if job.status == JobStatus.failed:
                    if job.job_type == JOB_TYPE_SEND_OUTBOUND:
                        await _mark_outbound_failed(session, job, exc)
                    else:
                        await _mark_message_failed(session, job, exc)
    return processed


async def _run_sla_evaluation() -> None:
    """Run one periodic SLA evaluation pass (idempotent, DB-protected).

    Runs directly in the worker loop instead of through the job queue because
    the evaluation itself is idempotent (unique idempotency keys + SAVEPOINTs),
    so concurrent workers and missed intervals are safe.
    """
    settings = get_settings()
    if not settings.sla_enabled:
        return
    from app.services.followups import evaluate_open_issues

    async with session_factory() as session:
        created = await evaluate_open_issues(session, settings=settings)
        await session.commit()
        if created:
            logger.info("SLA evaluation created %s follow-up event(s)", created)


async def _run_lid_resolution() -> int:
    """Periodically resolve temporary ``@lid`` reporters to real ``@c.us``
    numbers via the WAHA contacts API (idempotent, best-effort).

    Only candidates whose JID is a LID and who have not yet been resolved or
    failed are processed, so repeated runs are safe and cannot spam WAHA.
    """
    settings = get_settings()
    if not settings.waha_api_key:
        return 0
    resolved = 0
    async with session_factory() as session:
        candidates = (
            await session.scalars(
                select(Reporter)
                .where(
                    Reporter.whatsapp_jid.like("%@lid"),
                    Reporter.resolved_jid.is_(None),
                    Reporter.resolve_error.is_(None),
                )
                .order_by(Reporter.id)
                .limit(10)
            )
        ).all()
        for reporter in candidates:
            try:
                if await reporters_service.resolve_lid_phone(session, reporter, settings):
                    resolved += 1
                await session.commit()
            except Exception:  # noqa: BLE001 - never crash the sweep
                logger.exception("LID resolution failed for reporter %s", reporter.id)
                await session.rollback()
    if resolved:
        logger.info("Resolved %s reporter LID(s) to real phone numbers", resolved)
    return resolved


async def _watch() -> None:
    settings = get_settings()
    last_sla_eval = 0.0
    last_lid_resolve = 0.0
    while True:
        processed = await run_once(limit=10)
        now = time.monotonic()
        if now - last_sla_eval >= settings.sla_eval_interval_seconds:
            try:
                await _run_sla_evaluation()
            except Exception:  # noqa: BLE001 - never crash the worker loop
                logger.exception("SLA evaluation pass failed")
            last_sla_eval = now
        if now - last_lid_resolve >= settings.reporter_lid_resolve_interval_seconds:
            try:
                await _run_lid_resolution()
            except Exception:  # noqa: BLE001 - never crash the worker loop
                logger.exception("LID resolution sweep failed")
            last_lid_resolve = now
        if processed == 0:
            await asyncio.sleep(2)


def main() -> None:
    """Run the worker loop. Entry point: python -m app.jobs.worker"""
    asyncio.run(_watch())


if __name__ == "__main__":
    main()
