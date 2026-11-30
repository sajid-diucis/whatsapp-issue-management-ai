"""Issue evidence management (IEM) (M5).

Media bytes are never stored in PostgreSQL and never passed to the AI. They
are written to an abstracted storage backend (local disk for development,
object storage later) and ``Evidence`` rows keep the metadata needed to serve
them to the admin dashboard. Idempotency is enforced by the unique
(provider, provider_message_id) pair plus an explicit pre-check, so a
replayed webhook can never create a duplicate attachment.
"""

import hashlib
import logging
import mimetypes
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import BackgroundJob, Evidence, JobStatus, Message
from app.providers.base import MediaDownload

logger = logging.getLogger(__name__)


class MediaStorage(Protocol):
    """Storage contract for evidence blobs (swap out local for S3 later)."""

    def save(self, content: bytes, filename: str | None, mime_type: str | None) -> str:
        """Persist bytes and return a storage reference (never a URL)."""

    def resolve(self, storage_ref: str) -> Path:
        """Return the local path for a storage reference (private serving)."""


class LocalMediaStorage:
    """Local-disk storage under the configured media directory."""

    def __init__(self, base_dir: str):
        self.base_dir = Path(base_dir).resolve()

    def save(self, content: bytes, filename: str | None, mime_type: str | None) -> str:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        ext = ""
        if filename:
            ext = Path(filename).suffix.lower()
        if not ext and mime_type:
            ext = mimetypes.guess_extension(mime_type.split(";")[0].strip()) or ""
        digest = hashlib.sha256(content).hexdigest()[:16]
        name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename or "media").name)
        storage_name = f"{digest}_{name}" if name else f"{digest}"
        if ext and not storage_name.endswith(ext):
            storage_name = storage_name + ext
        target = (self.base_dir / storage_name).resolve()
        # Never escape the media directory.
        if not str(target).startswith(str(self.base_dir)):
            raise ValueError("unsafe storage reference")
        target.write_bytes(content)
        return target.relative_to(self.base_dir).as_posix()

    def resolve(self, storage_ref: str) -> Path:
        candidate = (self.base_dir / storage_ref).resolve()
        if not str(candidate).startswith(str(self.base_dir)):
            raise ValueError("unsafe storage reference")
        return candidate


def get_storage(settings: Settings) -> MediaStorage:
    """Return the configured media storage backend."""
    return LocalMediaStorage(settings.media_storage_dir)


def content_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


async def store_evidence(
    session: AsyncSession,
    *,
    provider: str,
    provider_message_id: str,
    media: MediaDownload,
    source: str | None,
    message_id: int | None,
    reporter_id: int | None,
    issue_id: int | None,
    settings: Settings,
    storage: MediaStorage | None = None,
) -> Evidence | None:
    """Persist media bytes and its metadata, idempotently.

    Returns the existing row when the same provider message was already
    stored (replayed webhook / retried job), else the new row.
    """
    existing = await session.scalar(
        select(Evidence).where(
            Evidence.provider == provider,
            Evidence.provider_message_id == provider_message_id,
        )
    )
    if existing is not None:
        # A replayed webhook or an out-of-order job can re-link previously
        # stored media to an issue once the report that caused it is known.
        # Fill only the fields that are still missing; never detach media from
        # an issue it is already attached to.
        if existing.issue_id is None and issue_id is not None:
            existing.issue_id = issue_id
        if existing.reporter_id is None and reporter_id is not None:
            existing.reporter_id = reporter_id
        if existing.message_id is None and message_id is not None:
            existing.message_id = message_id
        return existing
    if not media.content:
        logger.warning("Empty media payload for %s/%s", provider, provider_message_id)
        return None
    if len(media.content) > settings.media_max_size_bytes:
        logger.warning(
            "Media %s exceeds %s bytes; not stored",
            provider_message_id,
            settings.media_max_size_bytes,
        )
        return None
    storage = storage or get_storage(settings)
    ref = storage.save(media.content, media.filename, media.mime_type)
    evidence = Evidence(
        issue_id=issue_id,
        reporter_id=reporter_id,
        message_id=message_id,
        provider=provider,
        provider_message_id=provider_message_id,
        source=source,
        mime_type=(media.mime_type or "")[:120],
        file_size=len(media.content),
        filename=(media.filename or "")[:255] or None,
        storage_ref=ref,
        content_hash=content_hash(media.content),
    )
    session.add(evidence)
    await session.flush()
    logger.info("Stored evidence %s (%s bytes)", provider_message_id, len(media.content))
    return evidence


def evidence_file_path(storage: MediaStorage, storage_ref: str) -> Path:
    """Resolve (and verify) a storage reference for authenticated serving."""
    return storage.resolve(storage_ref)


def media_source_from_payload(message) -> str | None:
    """Extract the provider media reference (URL) from a stored message raw payload.

    WAHA puts media metadata under ``media`` with an absolute ``url``.
    """
    raw = message.raw_payload or {}
    media = raw.get("media")
    if isinstance(media, dict):
        url = media.get("url")
        if isinstance(url, str) and url:
            return url
    return None


async def link_recent_media(
    session: AsyncSession,
    *,
    issue,
    report_message: Message,
    window_minutes: int,
    max_attempts: int,
) -> int:
    """Attach media the reporter sent shortly before a genuine report to its issue.

    Time-window based on purpose (the reporter may upload photos before typing
    the text report, with no caption at all). Media messages from the same
    sender in the same channel received within ``window_minutes`` before
    ``report_message`` are linked to the issue:

    - already-downloaded evidence rows get their missing issue link filled in;
    - not-yet-downloaded media get a ``process_evidence`` job carrying the
      target issue id, so the download stores it already attached.

    Idempotent: re-running never double-links media and never double-queues a
    download for media that already has an evidence row.

    Returns the number of media messages linked or scheduled.
    """
    if not window_minutes or window_minutes <= 0:
        return 0
    if not report_message.sender_id or not report_message.channel_id:
        return 0
    report_time = report_message.received_at or datetime.now(timezone.utc)
    cutoff = report_time - timedelta(minutes=window_minutes)
    rows = (
        await session.execute(
            select(Message).where(
                Message.sender_id == report_message.sender_id,
                Message.channel_id == report_message.channel_id,
                Message.message_type == "media",
                Message.id != report_message.id,
                Message.received_at >= cutoff,
                Message.received_at <= report_time,
            )
        )
    ).scalars().all()
    linked = 0
    for media_message in rows:
        evidence = await session.scalar(
            select(Evidence).where(
                Evidence.provider == media_message.provider,
                Evidence.provider_message_id == media_message.provider_message_id,
            )
        )
        if evidence is not None:
            # Already downloaded: fill the missing link; never re-queue and
            # never detach media already attached to another issue.
            if evidence.issue_id is None:
                evidence.issue_id = issue.id
                linked += 1
            continue
        source = media_source_from_payload(media_message)
        if not source:
            continue
        session.add(
            BackgroundJob(
                job_type="process_evidence",
                payload={
                    "message_id": media_message.id,
                    "source": source,
                    "issue_id": issue.id,
                },
                status=JobStatus.queued.value,
                attempts=0,
                max_attempts=max_attempts,
            )
        )
        linked += 1
    return linked
