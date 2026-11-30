"""Webhook endpoint tests: verification, signature checks, ingestion, idempotency."""

import hashlib
import hmac
import json

from sqlalchemy import select

from app.models import BackgroundJob, Message

WEBHOOK_URL = "/api/v1/webhooks/whatsapp"
VERIFY_TOKEN = "test-verify-token"
APP_SECRET = "test-app-secret"


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()


def _text_payload(message_id="wamid.abc123", text="The lift is broken"):
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "15551234567", "phone_number_id": "123456789"},
                            "contacts": [{"profile": {"name": "Test"}, "wa_id": "919000000001"}],
                            "messages": [
                                {
                                    "from": "919000000001",
                                    "id": message_id,
                                    "timestamp": "1700000000",
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def _statuses_payload():
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": "123456789"},
                            "statuses": [{"id": "wamid.status1", "status": "delivered"}],
                        },
                    }
                ],
            }
        ],
    }


def _post(client, payload):
    body = json.dumps(payload).encode("utf-8")
    return client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json", "x-hub-signature-256": _sign(body)},
    )


# --- Verification (GET) ---


def test_webhook_verification_success(client):
    response = client.get(
        WEBHOOK_URL,
        params={"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "challenge456"},
    )
    assert response.status_code == 200
    assert response.text == "challenge456"


def test_webhook_verification_wrong_token_rejected(client):
    response = client.get(
        WEBHOOK_URL,
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "challenge456"},
    )
    assert response.status_code == 403


def test_webhook_verification_wrong_mode_rejected(client):
    response = client.get(
        WEBHOOK_URL,
        params={"hub.mode": "unsubscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "challenge456"},
    )
    assert response.status_code == 403


# --- Ingestion (POST) ---


async def test_valid_message_ingested(client, db_session_factory):
    response = _post(client, _text_payload())
    assert response.status_code == 200
    assert response.json() == {"status": "received", "created": 1, "duplicates": 0, "skipped": 0}

    async with db_session_factory() as session:
        message = await session.scalar(select(Message).where(Message.provider_message_id == "wamid.abc123"))
        assert message is not None
        assert message.text == "The lift is broken"
        assert message.provider == "meta_cloud_api"

        job = await session.scalar(select(BackgroundJob).where(BackgroundJob.job_type == "process_message"))
        assert job is not None
        assert job.status.value == "queued"


async def test_irrelevant_event_ignored(client, db_session_factory):
    response = _post(client, _statuses_payload())
    assert response.status_code == 200
    assert response.json() == {"status": "ignored", "messages": 0}

    async with db_session_factory() as session:
        message_count = await session.scalar(select(Message.id).where(Message.provider == "meta_cloud_api"))
        assert message_count is None


async def test_duplicate_delivery_is_idempotent(client, db_session_factory):
    first = _post(client, _text_payload())
    second = _post(client, _text_payload())
    assert first.json()["created"] == 1
    assert second.json() == {"status": "received", "created": 0, "duplicates": 1, "skipped": 0}

    async with db_session_factory() as session:
        message_count = await session.scalar(
            select(Message.id).where(Message.provider_message_id == "wamid.abc123")
        )
        job_count = await session.scalar(select(BackgroundJob.id).where(BackgroundJob.job_type == "process_message"))
        assert message_count is not None
        assert job_count is not None


def test_missing_signature_rejected(client):
    body = json.dumps(_text_payload()).encode("utf-8")
    response = client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 403


def test_bad_signature_rejected(client):
    body = json.dumps(_text_payload()).encode("utf-8")
    response = client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json", "x-hub-signature-256": "sha256=" + "0" * 64},
    )
    assert response.status_code == 403


def test_malformed_json_rejected(client):
    body = b"{not json"
    response = client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json", "x-hub-signature-256": _sign(body)},
    )
    assert response.status_code == 400


def test_oversized_payload_rejected(client):
    # conftest sets MAX_WEBHOOK_BYTES=1024; a body larger than that is refused
    # by middleware before signature verification.
    body = json.dumps(_text_payload(text="x" * 5000)).encode("utf-8")
    response = client.post(
        WEBHOOK_URL,
        content=body,
        headers={"content-type": "application/json", "x-hub-signature-256": _sign(body)},
    )
    assert response.status_code == 413