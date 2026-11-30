"""Unit tests for the WAHA provider: payload parsing and webhook HMAC security."""

import hashlib
import hmac

from app.core.config import Settings
from app.providers.waha.parser import parse_waha_webhook
from app.providers.waha.provider import WAHAProvider
from app.providers.waha.security import verify_webhook_hmac

SECRET = "test-waha-secret"


def _message_envelope(payload, event="message", session="default"):
    return {"event": event, "session": session, "payload": payload}


def _text_payload(**overrides):
    message = {
        "id": overrides.get("message_id", "true_8801711111111@c.us_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"),
        "timestamp": overrides.get("timestamp", 1700000000),
        "from": overrides.get("from", "8801711111111@c.us"),
        "fromMe": overrides.get("fromMe", False),
        "to": overrides.get("to", "8801711111111@c.us"),
        "body": overrides.get("body", "The lift is broken"),
        "hasMedia": overrides.get("hasMedia", False),
    }
    if "participant" in overrides:
        message["participant"] = overrides["participant"]
    return _message_envelope(message)


# --- parsing: private chats ---


def test_parse_private_message():
    events = parse_waha_webhook(_text_payload())
    assert len(events) == 1
    event = events[0]
    assert event.provider == "waha"
    assert event.provider_message_id == "true_8801711111111@c.us_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    assert event.provider_account_id == "default"
    assert event.sender_id == "8801711111111@c.us"
    assert event.channel_id == "8801711111111@c.us"
    assert event.channel_type == "private"
    assert event.message_type == "text"
    assert event.text == "The lift is broken"
    assert event.provider_timestamp is not None
    assert event.raw["id"] == event.provider_message_id


def test_parse_group_message():
    payload = _text_payload(
        message_id="true_120363000000000000@g.us_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA_9999@lid",
        participant="8801711111111@c.us",
    )
    payload["payload"]["from"] = "120363000000000000@g.us"
    payload["payload"]["to"] = "120363000000000000@g.us"
    events = parse_waha_webhook(payload)
    assert len(events) == 1
    event = events[0]
    assert event.channel_id == "120363000000000000@g.us"
    assert event.channel_type == "group"
    assert event.sender_id == "8801711111111@c.us"
    assert event.text == "The lift is broken"


def test_parse_media_message_keeps_caption():
    payload = _text_payload(body="Photo of the leak", hasMedia=True)
    events = parse_waha_webhook(payload)
    assert events[0].message_type == "media"
    assert events[0].text == "Photo of the leak"


def test_parse_own_message_is_ignored():
    payload = _text_payload(fromMe=True)
    assert parse_waha_webhook(payload) == []


def test_parse_non_message_event_is_ignored():
    assert parse_waha_webhook(_message_envelope({}, event="session.status")) == []
    assert parse_waha_webhook(_message_envelope({}, event="message.ack")) == []


def test_parse_malformed_payload_is_safe():
    assert parse_waha_webhook({}) == []
    assert parse_waha_webhook({"event": "message"}) == []  # no payload
    assert parse_waha_webhook({"event": "message", "payload": {}}) == []  # no id
    assert parse_waha_webhook({"event": "message", "payload": None}) == []
    assert parse_waha_webhook(None) == []
    assert parse_waha_webhook("not a dict") == []


def test_parse_invalid_timestamp_is_ignored():
    payload = _text_payload(timestamp="not-a-number")
    assert parse_waha_webhook(payload)[0].provider_timestamp is None


# --- webhook HMAC security ---


def test_verify_hmac_ok_and_bad():
    body = b'{"event":"message"}'
    signature = hmac.new(SECRET.encode(), body, hashlib.sha512).hexdigest()
    assert verify_webhook_hmac(body, signature, SECRET) is True
    assert verify_webhook_hmac(body, "0" * 128, SECRET) is False
    assert verify_webhook_hmac(body, None, SECRET) is False
    assert verify_webhook_hmac(body, signature, "") is False


def test_provider_uses_settings():
    provider = WAHAProvider(Settings(waha_webhook_secret=SECRET))
    body = b'{"event":"message"}'
    signature = hmac.new(SECRET.encode(), body, hashlib.sha512).hexdigest()
    assert provider.verify_webhook_request({"x-webhook-hmac": signature}, body) is True
    assert provider.verify_webhook_request({"x-webhook-hmac": "0" * 128}, body) is False
    assert provider.verify_webhook_request({}, body) is False