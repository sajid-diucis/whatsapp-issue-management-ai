"""Unit tests for Meta Cloud API payload parsing and webhook security."""

import hashlib
import hmac

from app.core.config import Settings
from app.providers.meta.parser import parse_meta_webhook
from app.providers.meta.provider import MetaCloudAPIProvider
from app.providers.meta.security import verify_hub_request, verify_webhook_signature

SECRET = "test-app-secret"


def _text_payload(**overrides):
    message = {
        "from": "919000000001",
        "id": overrides.get("message_id", "wamid.abc123"),
        "timestamp": "1700000000",
        "type": "text",
        "text": {"body": overrides.get("text", "The lift is broken")},
    }
    if "chat" in overrides:
        message["chat"] = overrides["chat"]
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "15551234567", "phone_number_id": "123456789"},
        "contacts": [{"profile": {"name": "Test"}, "wa_id": "919000000001"}],
        "messages": [message],
    }
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "1", "changes": [{"field": "messages", "value": value}]}],
    }
    return payload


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


def test_parse_text_message():
    events = parse_meta_webhook(_text_payload())
    assert len(events) == 1
    event = events[0]
    assert event.provider == "meta_cloud_api"
    assert event.provider_message_id == "wamid.abc123"
    assert event.sender_id == "919000000001"
    assert event.channel_id == "919000000001"
    assert event.channel_type == "private"
    assert event.text == "The lift is broken"
    assert event.provider_timestamp is not None
    assert event.raw["type"] == "text"


def test_parse_group_message():
    payload = _text_payload(chat={"id": "120363000000000000@g.us", "type": "group"})
    events = parse_meta_webhook(payload)
    assert events[0].channel_id == "120363000000000000@g.us"
    assert events[0].channel_type == "group"


def test_parse_statuses_only_returns_nothing():
    assert parse_meta_webhook(_statuses_payload()) == []


def test_parse_malformed_payload_is_safe():
    assert parse_meta_webhook({"not": "the right shape"}) == []
    assert parse_meta_webhook({}) == []
    assert parse_meta_webhook(None) == []


def test_verify_signature_ok_and_bad():
    body = b'{"hello":"world"}'
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert verify_webhook_signature(body, signature, SECRET) is True
    assert verify_webhook_signature(body, "sha256=" + "0" * 64, SECRET) is False
    assert verify_webhook_signature(body, None, SECRET) is False
    assert verify_webhook_signature(body, signature, "") is False


def test_verify_hub_request():
    assert verify_hub_request("subscribe", "token123", "challenge456", "token123") is True
    assert verify_hub_request("subscribe", "wrong", "challenge456", "token123") is False
    assert verify_hub_request("unsubscribe", "token123", "challenge456", "token123") is False
    assert verify_hub_request("subscribe", "token123", None, "token123") is False


def test_provider_uses_settings():
    provider = MetaCloudAPIProvider(Settings(webhook_verify_token="t", meta_app_secret=SECRET))
    assert provider.verify_webhook_request({"x-hub-signature-256": "sha256=" + "0" * 64}, b"x") is False
    assert provider.validate_webhook_verification("unsubscribe", "t", "c") is False