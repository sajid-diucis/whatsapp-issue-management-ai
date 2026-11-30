"""Parser for Meta Cloud API webhook payloads -> normalized InboundMessage."""

import logging
from datetime import datetime, timezone
from typing import Any

from app.providers.base import InboundMessage

logger = logging.getLogger(__name__)

# Message types we extract text from.
_TEXT_BEARING_TYPES = {"text", "button", "interactive"}


def _extract_text(message: dict[str, Any]) -> str | None:
    message_type = message.get("type")
    if message_type == "text":
        return (message.get("text") or {}).get("body")
    if message_type == "button":
        return (message.get("button") or {}).get("text")
    if message_type == "interactive":
        interactive = message.get("interactive") or {}
        if interactive.get("type") == "button_reply":
            return ((interactive.get("button_reply") or {}).get("title"))
        return ((interactive.get("text") or {}).get("body"))
    # Media messages may carry a caption; treat it as text when present.
    media = message.get(message_type) if message_type else None
    if isinstance(media, dict):
        return media.get("caption")
    return None


def _to_channel(message: dict[str, Any], sender_id: str | None) -> tuple[str | None, str]:
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    chat_type = chat.get("type")
    if chat_id:
        channel_type = "group" if chat_type == "group" else "private"
        return chat_id, channel_type
    return sender_id, "private"


def parse_meta_webhook(payload: dict[str, Any]) -> list[InboundMessage]:
    """Parse a Meta Cloud API webhook payload into inbound messages.

    Non-message events (e.g. status updates, delivery receipts) are ignored.
    Unknown/malformed message entries are skipped defensively. A non-dict
    payload (e.g. a JSON `null`) is treated as empty.
    """
    messages: list[InboundMessage] = []
    if not isinstance(payload, dict):
        return []

    # Profile names arrive in a contacts array at the value level; they are
    # display-only and frequently unavailable, never used for identity.
    contacts_by_wa_id = {}
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for contact in value.get("contacts") or []:
                if not isinstance(contact, dict):
                    continue
                wa_id = contact.get("wa_id")
                profile = contact.get("profile") or {}
                if wa_id and isinstance(profile.get("name"), str):
                    contacts_by_wa_id[str(wa_id)] = profile["name"]
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            if value.get("messaging_product") != "whatsapp":
                continue
            provider_account_id = (value.get("metadata") or {}).get("phone_number_id")
            for raw_message in value.get("messages") or []:
                if not isinstance(raw_message, dict):
                    continue
                message_id = raw_message.get("id")
                if not message_id:
                    continue
                sender_id = raw_message.get("from")
                channel_id, channel_type = _to_channel(raw_message, sender_id)
                timestamp_raw = raw_message.get("timestamp")
                provider_timestamp = None
                try:
                    if timestamp_raw:
                        provider_timestamp = datetime.fromtimestamp(int(timestamp_raw), tz=timezone.utc)
                except (TypeError, ValueError):
                    logger.warning("Ignoring invalid timestamp for message %s", message_id)

                profile_name = contacts_by_wa_id.get(str(sender_id)) if sender_id else None
                messages.append(
                    InboundMessage(
                        provider="meta_cloud_api",
                        provider_message_id=str(message_id),
                        provider_account_id=provider_account_id,
                        sender_id=sender_id,
                        sender_name=profile_name,
                        channel_id=channel_id,
                        channel_type=channel_type,
                        message_type=str(raw_message.get("type") or "unknown"),
                        text=_extract_text(raw_message),
                        provider_timestamp=provider_timestamp,
                        raw=raw_message,
                    )
                )
    return messages