"""Parser for WAHA (WhatsApp HTTP API) webhook payloads -> normalized InboundMessage.

WAHA delivers one event per HTTP POST, wrapped in an envelope:

    {
      "id": "evt_...", "timestamp": 1741249702485,
      "event": "message", "session": "default",
      "me": {...}, "environment": {...}, "engine": "WEBJS",
      "payload": {
        "id": "true_11111111111@c.us_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "timestamp": 1667561485,
        "from": "11111111111@c.us",     // chat id: @c.us private, @g.us group
        "fromMe": false,
        "to": "11111111111@c.us",
        "participant": "...",           // group sender, when applicable
        "body": "Hi there!",
        "hasMedia": false,
        "_data": {...}
      }
    }

Only ``message`` events are converted; every other event type (acks, status
changes, reactions, ...) is ignored safely. Messages sent by our own session
(``fromMe``) are not inbound reports and are skipped.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from app.providers.base import InboundMessage

logger = logging.getLogger(__name__)

PROVIDER_NAME = "waha"
GROUP_CHAT_SUFFIX = "@g.us"
MESSAGE_EVENT = "message"


def _channel_type(chat_id: str | None) -> str:
    """Classify a WAHA chat id as ``group`` or ``private``."""
    if chat_id and chat_id.endswith(GROUP_CHAT_SUFFIX):
        return "group"
    return "private"


def _message_type(message: dict[str, Any]) -> str:
    """Infer a stable message type from fields WAHA always provides.

    WAHA message payloads do not include a ``type`` field (unlike the Cloud
    API), so we derive one: media when a file is attached (a caption is still
    kept in ``text``), otherwise text when a body is present, else unknown.
    """
    if message.get("hasMedia"):
        return "media"
    if message.get("body"):
        return "text"
    return "unknown"


def _provider_timestamp(raw: Any) -> datetime | None:
    """Convert a WAHA unix-seconds timestamp (int or float) to UTC datetime."""
    try:
        if raw is None:
            return None
        return datetime.fromtimestamp(float(raw), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        logger.warning("Ignoring invalid WAHA timestamp %r", raw)
        return None


def parse_waha_webhook(payload: dict[str, Any]) -> list[InboundMessage]:
    """Parse one WAHA webhook envelope into normalized inbound messages.

    The envelope carries at most one message, so the list is empty or has a
    single item. Malformed, non-message, and outbound (``fromMe``) events
    yield an empty list; nothing raises on bad input.
    """
    if not isinstance(payload, dict):
        return []
    if payload.get("event") != MESSAGE_EVENT:
        return []

    message = payload.get("payload")
    if not isinstance(message, dict):
        return []

    message_id = message.get("id")
    if not message_id:
        logger.warning("Ignoring WAHA message event without an id")
        return []
    if message.get("fromMe"):
        logger.debug("Ignoring outbound WAHA message %s", message_id)
        return []

    chat_id = message.get("from")
    sender_id = message.get("participant")
    if sender_id is None and not str(chat_id).endswith(GROUP_CHAT_SUFFIX):
        # Private chats identify the sender by the chat id itself.
        sender_id = chat_id

    # WAHA push names live under _data.notifyName / _data.pushName (may be
    # missing or stale). We only ever use them for display, never identity.
    sender_name = None
    data = message.get("_data") if isinstance(message.get("_data"), dict) else {}
    for key in ("notifyName", "pushName", "name"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            sender_name = value.strip()
            break

    return [
        InboundMessage(
            provider=PROVIDER_NAME,
            provider_message_id=str(message_id),
            provider_account_id=payload.get("session"),
            sender_id=sender_id,
            sender_name=sender_name,
            channel_id=chat_id,
            channel_type=_channel_type(chat_id),
            message_type=_message_type(message),
            text=message.get("body"),
            provider_timestamp=_provider_timestamp(message.get("timestamp")),
            raw=message,
        )
    ]