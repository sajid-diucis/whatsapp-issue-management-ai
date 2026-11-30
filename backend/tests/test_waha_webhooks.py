"""WAHA webhook endpoint tests: HMAC auth, private/group ingestion, idempotency."""

import hashlib
import hmac
import json

from sqlalchemy import select

from app.models import BackgroundJob, Message

WEBHOOK_URL = "/api/v1/webhooks/waha"
WAHA_SECRET = "test-waha-secret"


def _sign(body: bytes) -> str:
    # WAHA computes HMAC-SHA512 over the raw body and hex-encodes it.
    return hmac.new(WAHA_SECRET.encode(), body, hashlib.sha512).hexdigest()


def _message_payload(message_id="true_8801711111111@c.us_AAA", **overrides):
    message = {
        "id": message_id,
        "timestamp": 1700000000,
        "from": "8801711111111@c.us",
        "fromMe": False,
        "to": "8801711111111@c.us",
        "body": "The lift is broken",
        "hasMedia": False,
    }
    message.update(overrides)
    return {"event": "message", "session": "default", "payload": message}


def _post(client, payload):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json", "x-webhook-hmac": _sign(body)},
    )


async def _count_messages(session, provider_message_id):
    return await session.scalar(select(Message.id).where(Message.provider_message_id == provider_message_id))


async def test_private_message_ingested(client, db_session_factory):
    response = _post(client, _message_payload())
    assert response.status_code == 200
    assert response.json() == {"status": "received", "created": 1, "duplicates": 0, "skipped": 0}

    async with db_session_factory() as session:
        message = await session.scalar(
            select(Message).where(Message.provider_message_id == "true_8801711111111@c.us_AAA")
        )
        assert message is not None
        assert message.provider == "waha"
        assert message.sender_id == "8801711111111@c.us"
        assert message.channel_id == "8801711111111@c.us"
        assert message.channel_type == "private"
        assert message.text == "The lift is broken"

        job = await session.scalar(select(BackgroundJob).where(BackgroundJob.job_type == "process_message"))
        assert job is not None
        assert job.payload["message_id"] == message.id


async def test_group_message_ingested(client, db_session_factory):
    payload = _message_payload(
        message_id="true_120363000@g.us_BBB",
        participant="8801711111111@c.us",
        body="Water pipe burst in block C",
    )
    payload["payload"]["from"] = "120363000@g.us"
    payload["payload"]["to"] = "120363000@g.us"
    response = _post(client, payload)
    assert response.status_code == 200
    assert response.json()["created"] == 1

    async with db_session_factory() as session:
        message = await session.scalar(select(Message).where(Message.provider_message_id == "true_120363000@g.us_BBB"))
        assert message is not None
        assert message.channel_id == "120363000@g.us"
        assert message.channel_type == "group"
        assert message.sender_id == "8801711111111@c.us"
        assert message.text == "Water pipe burst in block C"


async def test_own_outgoing_message_ignored(client, db_session_factory):
    response = _post(client, _message_payload(message_id="true_8801711111111@c.us_OWN", fromMe=True))
    assert response.status_code == 200
    assert response.json() == {"status": "ignored", "messages": 0}

    async with db_session_factory() as session:
        assert await _count_messages(session, "true_8801711111111@c.us_OWN") is None


async def test_irrelevant_event_ignored(client, db_session_factory):
    response = _post(client, {"event": "session.status", "session": "default", "payload": {"status": "WORKING"}})
    assert response.status_code == 200
    assert response.json() == {"status": "ignored", "messages": 0}

    async with db_session_factory() as session:
        message_count = await session.scalar(select(Message.id).where(Message.provider == "waha"))
        assert message_count is None


async def test_duplicate_delivery_is_idempotent(client, db_session_factory):
    first = _post(client, _message_payload())
    second = _post(client, _message_payload())
    assert first.json()["created"] == 1
    assert second.json() == {"status": "received", "created": 0, "duplicates": 1, "skipped": 0}

    async with db_session_factory() as session:
        message_count = await _count_messages(session, "true_8801711111111@c.us_AAA")
        job_count = await session.scalar(select(BackgroundJob.id).where(BackgroundJob.job_type == "process_message"))
        assert message_count is not None
        assert job_count is not None


def test_missing_hmac_rejected(client):
    body = json.dumps(_message_payload()).encode("utf-8")
    response = client.post(WEBHOOK_URL, content=body, headers={"content-type": "application/json"})
    assert response.status_code == 403


def test_bad_hmac_rejected(client):
    body = json.dumps(_message_payload()).encode("utf-8")
    response = client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json", "x-webhook-hmac": "0" * 128},
    )
    assert response.status_code == 403


def test_malformed_json_rejected(client):
    body = b"{not json"
    response = client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json", "x-webhook-hmac": _sign(body)},
    )
    assert response.status_code == 400


def test_oversized_payload_rejected(client):
    body = json.dumps(_message_payload(body="x" * 5000)).encode("utf-8")
    response = client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json", "x-webhook-hmac": _sign(body)},
    )
    assert response.status_code == 413