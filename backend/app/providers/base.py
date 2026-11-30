"""Provider abstraction for WhatsApp integrations.

The core ingestion logic depends only on this module, so the underlying
provider (official Meta Cloud API today, a web gateway later) can be
replaced without touching the rest of the system.
"""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class InboundMessage(BaseModel):
    """Normalized incoming message, independent of the provider."""

    provider: str
    provider_message_id: str
    provider_account_id: str | None = None
    sender_id: str | None = None
    sender_name: str | None = None
    channel_id: str | None = None
    channel_type: Literal["private", "group"] = "private"
    message_type: str
    text: str | None = None
    provider_timestamp: datetime | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class MediaDownload(BaseModel):
    """Raw media payload downloaded from a provider (M5 evidence)."""

    content: bytes
    mime_type: str | None = None
    filename: str | None = None


class ProviderError(Exception):
    """Base class for WhatsApp provider failures."""


class RetryableProviderError(ProviderError):
    """Transient failure (timeout, 5xx, network): the job should be retried."""


class NonRetryableProviderError(ProviderError):
    """Permanent failure (unsupported feature, invalid destination): retrying
    will not help and the message should be dead-lettered."""


class WhatsAppProvider(ABC):
    """Interface implemented by all WhatsApp providers."""

    name: str

    @abstractmethod
    def parse_webhook(self, payload: dict[str, Any]) -> list[InboundMessage]:
        """Parse a provider webhook payload into normalized inbound messages."""

    async def send_text(
        self,
        chat_id: str,
        text: str,
        *,
        reply_to: str | None = None,
    ) -> str | None:
        """Send a text message (optionally as a quoted reply).

        Returns the provider message id when available, or None when the
        provider does not expose one. Raises ``RetryableProviderError`` for
        transient failures and ``NonRetryableProviderError`` when sending is
        not supported by this provider or the destination is invalid.
        """
        raise NonRetryableProviderError(f"provider {self.name} does not support sending")

    async def download_media(self, source: str) -> MediaDownload | None:
        """Download the raw bytes of a received media message (M5 evidence).

        ``source`` is a provider-specific media reference (e.g. the media URL
        captured in the inbound webhook payload). Returns a ``MediaDownload``
        or None when the media is unavailable (deleted/expired). Raises
        ``RetryableProviderError`` for transient failures and
        ``NonRetryableProviderError`` when unsupported by this provider.
        """
        raise NonRetryableProviderError(
            f"provider {self.name} does not support media download"
        )