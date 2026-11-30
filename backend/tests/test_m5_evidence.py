"""M5 evidence (IEM) tests: storage, hashing, idempotency, auth."""

import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models import BackgroundJob, Evidence, Issue, JobStatus, Message
from app.providers.base import MediaDownload
from app.services import evidence as evidence_service
from app.services.evidence import (
    LocalMediaStorage,
    get_storage,
    link_recent_media,
    media_source_from_payload,
    store_evidence,
)
from admin_helpers import create_admin, run_async

from conftest import TestSessionFactory

MEDIA_DIR = os.path.join(tempfile.gettempdir(), "m5_media_test")


@pytest.fixture(autouse=True)
def _clean_media_dir():
    os.makedirs(MEDIA_DIR, exist_ok=True)
    yield
    for f in os.listdir(MEDIA_DIR):
        os.remove(os.path.join(MEDIA_DIR, f))


def _settings(**overrides):
    max_bytes = overrides.pop("media_max_size_bytes", 1000)
    return Settings(media_storage_dir=MEDIA_DIR, media_max_size_bytes=max_bytes, **overrides)


async def test_store_evidence_writes_file_and_metadata(db_session):
    settings = _settings()
    evidence = await store_evidence(
        db_session,
        provider="waha",
        provider_message_id="wamid.ev1",
        media=MediaDownload(content=b"fake-image-bytes", mime_type="image/jpeg", filename="photo.jpg"),
        source="group",
        message_id=None,
        reporter_id=None,
        issue_id=None,
        settings=settings,
    )
    assert evidence is not None
    import hashlib

    assert evidence.content_hash == hashlib.sha256(b"fake-image-bytes").hexdigest()
    storage = get_storage(settings)
    path = storage.resolve(evidence.storage_ref)
    assert path.is_file()
    assert path.read_bytes() == b"fake-image-bytes"
    assert evidence.mime_type == "image/jpeg"
    assert evidence.file_size == len(b"fake-image-bytes")
    await db_session.commit()


async def test_store_evidence_idempotent(db_session):
    settings = _settings()
    first = await store_evidence(
        db_session,
        provider="waha",
        provider_message_id="wamid.ev2",
        media=MediaDownload(content=b"bytes", mime_type="image/png"),
        source="group",
        message_id=None,
        reporter_id=None,
        issue_id=None,
        settings=settings,
    )
    second = await store_evidence(
        db_session,
        provider="waha",
        provider_message_id="wamid.ev2",
        media=MediaDownload(content=b"bytes", mime_type="image/png"),
        source="group",
        message_id=None,
        reporter_id=None,
        issue_id=None,
        settings=settings,
    )
    assert second.id == first.id
    assert await db_session.scalar(select(func.count()).select_from(Evidence)) == 1
    await db_session.commit()


async def test_store_evidence_rejects_oversized(db_session):
    settings = _settings(media_max_size_bytes=5)
    result = await store_evidence(
        db_session,
        provider="waha",
        provider_message_id="wamid.ev3",
        media=MediaDownload(content=b"1234567890", mime_type="image/png"),
        source="group",
        message_id=None,
        reporter_id=None,
        issue_id=None,
        settings=settings,
    )
    assert result is None
    assert await db_session.scalar(select(func.count()).select_from(Evidence)) == 0
    await db_session.commit()


def test_local_storage_never_escapes_base_dir():
    storage = LocalMediaStorage(MEDIA_DIR)
    ref = storage.save(b"x", "a.png", "image/png")
    with pytest.raises(ValueError):
        storage.resolve("../escape.png")


def test_media_source_from_payload():
    message = Message(
        provider="waha",
        provider_message_id="wamid.ev4",
        channel_type="group",
        message_type="media",
        raw_payload={"media": {"url": "http://waha:3000/api/m1/media"}},
    )
    assert media_source_from_payload(message) == "http://waha:3000/api/m1/media"


# --- Evidence backfill: media sent shortly BEFORE a report (time-window rule) ---


def _now():
    return datetime.now(timezone.utc)


async def _backfill_world(
    db_session,
    *,
    media_offset_minutes,
    media_sender="8801711111111@c.us",
    report_sender="8801711111111@c.us",
    window_minutes=10,
    max_attempts=3,
    run_link=True,
):
    """Seed a report message + a media message and run link_recent_media."""
    now = _now()
    report = Message(
        provider="waha",
        provider_message_id="wamid.rep",
        sender_id=report_sender,
        channel_id="120363000000000000@g.us",
        channel_type="group",
        message_type="text",
        text="panir kol bhenge gese",
        raw_payload={},
        received_at=now,
    )
    db_session.add(report)
    img = Message(
        provider="waha",
        provider_message_id="wamid.img",
        sender_id=media_sender,
        channel_id="120363000000000000@g.us",
        channel_type="group",
        message_type="media",
        text="",
        raw_payload={"media": {"url": "http://waha:3000/api/m1/media"}},
        received_at=now - timedelta(minutes=media_offset_minutes),
    )
    db_session.add(img)
    issue = Issue(
        ref_id="ISS-BACKFILL-1",
        title="Water pipe broken",
        description="panir kol bhenge gese",
        category="infrastructure",
        urgency="medium",
        status="new",
    )
    db_session.add(issue)
    await db_session.flush()
    linked = 0
    if run_link:
        linked = await link_recent_media(
            db_session,
            issue=issue,
            report_message=report,
            window_minutes=window_minutes,
            max_attempts=max_attempts,
        )
    return report, img, issue, linked


async def test_backfill_queues_evidence_within_window(db_session):
    report, img, issue, linked = await _backfill_world(db_session, media_offset_minutes=5)
    assert linked == 1
    job = await db_session.scalar(
        select(BackgroundJob).where(BackgroundJob.job_type == "process_evidence")
    )
    assert job is not None
    assert job.status == JobStatus.queued.value
    assert job.payload.get("message_id") == img.id
    assert job.payload.get("source") == "http://waha:3000/api/m1/media"
    assert job.payload.get("issue_id") == issue.id
    await db_session.commit()


async def test_backfill_ignores_media_older_than_window(db_session):
    _, _, _, linked = await _backfill_world(db_session, media_offset_minutes=15)
    assert linked == 0
    assert await db_session.scalar(select(func.count()).select_from(BackgroundJob)) == 0
    await db_session.commit()


async def test_backfill_disabled_with_zero_window(db_session):
    _, _, _, linked = await _backfill_world(db_session, media_offset_minutes=5, window_minutes=0)
    assert linked == 0
    assert await db_session.scalar(select(func.count()).select_from(BackgroundJob)) == 0
    await db_session.commit()


async def test_backfill_ignores_media_from_other_sender(db_session):
    _, _, _, linked = await _backfill_world(
        db_session, media_offset_minutes=5, media_sender="8801722222222@c.us"
    )
    assert linked == 0
    await db_session.commit()


async def test_backfill_fills_unlinked_evidence_without_new_job(db_session):
    report, img, issue, linked = await _backfill_world(
        db_session, media_offset_minutes=5, run_link=False
    )
    # Simulate the image already being downloaded before the report arrived:
    # an evidence row exists but is not yet attached to any issue.
    existing = Evidence(
        provider="waha",
        provider_message_id="wamid.img",
        issue_id=None,
        message_id=img.id,
        source="group",
        mime_type="image/jpeg",
        file_size=11,
        filename="photo.jpg",
        storage_ref="photo.jpg",
    )
    db_session.add(existing)
    await db_session.flush()

    linked = await link_recent_media(
        db_session,
        issue=issue,
        report_message=report,
        window_minutes=10,
        max_attempts=3,
    )
    assert linked == 1
    assert existing.issue_id == issue.id
    # No download job: the media is already on disk.
    assert await db_session.scalar(select(func.count()).select_from(BackgroundJob)) == 0
    await db_session.commit()


# --- API authorization ---


def _client_with_settings(**overrides):
    """Client whose settings dependency points at the test media dir."""
    application = create_app()

    async def override_get_db():
        async with TestSessionFactory() as session:
            yield session

    application.dependency_overrides[get_db] = override_get_db
    application.dependency_overrides[get_settings] = lambda: Settings(media_storage_dir=MEDIA_DIR, **overrides)
    return TestClient(application)


def test_evidence_download_requires_auth(client, db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", "TestPassword123!", role="super_admin"))
    settings = _settings()
    storage = get_storage(settings)
    ref = storage.save(b"image", "pic.png", "image/png")

    async def _seed():
        async with db_session_factory() as session:
            session.add(
                Evidence(
                    provider="waha",
                    provider_message_id="wamid.ev_api",
                    storage_ref=ref,
                    mime_type="image/png",
                    file_size=5,
                    filename="pic.png",
                )
            )
            await session.commit()
    run_async(_seed())

    resp = client.get("/api/v1/admin/evidence/1/download")
    assert resp.status_code == 401


def test_evidence_download_serves_file_to_admin(db_session_factory):
    run_async(create_admin(db_session_factory, "boss@example.com", "TestPassword123!", role="super_admin"))
    settings = _settings()
    storage = get_storage(settings)
    ref = storage.save(b"image-bytes", "pic.png", "image/png")

    async def _seed():
        async with db_session_factory() as session:
            session.add(
                Evidence(
                    provider="waha",
                    provider_message_id="wamid.ev_api2",
                    storage_ref=ref,
                    mime_type="image/png",
                    file_size=11,
                    filename="pic.png",
                )
            )
            await session.commit()
            return await session.scalar(select(Evidence.id))
    evidence_id = run_async(_seed())

    with _client_with_settings() as tc:
        login = tc.post(
            "/api/v1/admin/auth/login",
            json={"email": "boss@example.com", "password": "TestPassword123!"},
        )
        assert login.status_code == 200
        resp = tc.get(f"/api/v1/admin/evidence/{evidence_id}/download")
        assert resp.status_code == 200
        assert resp.content == b"image-bytes"
        assert resp.headers["content-type"].startswith("image/png")
