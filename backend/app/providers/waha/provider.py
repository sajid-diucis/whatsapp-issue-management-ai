"""WAHA (WhatsApp HTTP API) provider adapter (unofficial web-gateway).

Inbound: authenticates webhooks with an HMAC-SHA512 signature (``X-Webhook-Hmac``)
over the raw body when an ``hmac.key`` is configured, so unlike Meta there is no
hub-style GET verification endpoint.

Outbound: sends messages through the WAHA REST API (``POST /api/sendText``),
reusing the same ``X-Api-Key`` configured for the gateway. A ``reply_to`` value
makes WAHA deliver the message as a quote of the referenced inbound message,
which is used for acknowledgements.
"""

import logging
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.providers.base import (
    InboundMessage,
    MediaDownload,
    NonRetryableProviderError,
    RetryableProviderError,
    WhatsAppProvider,
)
from app.providers.waha.parser import parse_waha_webhook
from app.providers.waha.security import verify_webhook_hmac

logger = logging.getLogger(__name__)


def _coerce_message_id(value: Any) -> str | None:
    """Return a string message id from WAHA values of several shapes."""
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        nested = value.get("id")
        if isinstance(nested, str) and nested:
            return nested
    return None


def _message_id_from_response(data: dict[str, Any]) -> str | None:
    """Extract the sent message id from a WAHA sendText response.

    WAHA versions differ: the id may be a plain string at the top level, a
    serialized MessageKey object, nested under ``key``, or under ``message``.
    Only ever return a string so the value can be stored safely.
    """
    for key in ("id", "key"):
        found = _coerce_message_id(data.get(key))
        if found is not None:
            return found
    message = data.get("message")
    if isinstance(message, dict):
        return _coerce_message_id(message.get("id"))
    return None


class WAHAProvider(WhatsAppProvider):
    """Adapter for WAHA - a self-hosted WhatsApp HTTP API (web engine)."""

    def _media_url(self, source: str) -> str:
        """Resolve a media reference to a downloadable HTTP(S) URL.

        WAHA webhook payloads expose absolute `media.url` values (already
        served by the gateway); for older/manual references we fall back to
        the documented `GET /api/{session}/messages/{messageId}/media`
        endpoint. Anything else is not a reference we can fetch.
        """
        if source.startswith(("http://", "https://")):
            return source
        if not self.settings.waha_session:
            raise NonRetryableProviderError("WAHA session is not configured for media download")
        base = self.settings.waha_api_url.rstrip("/")
        return f"{base}/api/{self.settings.waha_session}/messages/{source}/media"

    name = "waha"

    def __init__(self, settings: Settings):
        self.settings = settings

    def verify_webhook_request(self, headers: Any, body: bytes) -> bool:
        signature = headers.get("x-webhook-hmac")
        return verify_webhook_hmac(body, signature, self.settings.waha_webhook_secret)

    def parse_webhook(self, payload: dict[str, Any]) -> list[InboundMessage]:
        return parse_waha_webhook(payload)

    async def send_text(
        self,
        chat_id: str,
        text: str,
        *,
        reply_to: str | None = None,
    ) -> str | None:
        """Send a text message through WAHA, optionally quoting another message.

        The payload uses WAHA's ``sendText`` contract: ``chatId``, ``text``, and
        an optional ``reply_to`` provider message id. Returns the provider
        message id as a string when WAHA exposes one, else None.
        """
        settings = self.settings
        if not settings.waha_api_key:
            raise NonRetryableProviderError("WAHA_API_KEY is not configured for outbound messaging")

        url = f"{settings.waha_api_url.rstrip('/')}/api/sendText"
        payload: dict[str, Any] = {
            "session": settings.waha_session,
            "chatId": chat_id,
            "text": text,
        }
        if reply_to:
            payload["reply_to"] = reply_to

        try:
            async with httpx.AsyncClient(timeout=settings.waha_api_timeout_seconds) as client:
                response = await client.post(
                    url,
                    json=payload,
                    headers={"X-Api-Key": settings.waha_api_key},
                )
        except httpx.HTTPError as exc:
            logger.warning("WAHA send request failed: %s", exc)
            raise RetryableProviderError(f"WAHA send request failed: {exc}") from None

        if response.status_code >= 400:
            if response.status_code in (408, 429) or response.status_code >= 500:
                logger.warning("WAHA send failed with status %s", response.status_code)
                raise RetryableProviderError(f"WAHA send failed with status {response.status_code}")
            raise NonRetryableProviderError(
                f"WAHA send rejected with status {response.status_code}"
            )

        try:
            data = response.json()
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        return _message_id_from_response(data)

    async def download_media(self, source: str) -> MediaDownload | None:
        """Download raw media bytes from WAHA (M5 evidence).

        `source` is the media URL (or message id) captured in the inbound
        payload. The request is authenticated with the same `X-Api-Key` as
        the rest of the gateway. Returns None when the media is no longer
        available; raises `RetryableProviderError` for transient failures
        and `NonRetryableProviderError` when downloading is not possible.
        """
        settings = self.settings
        if not settings.waha_api_key:
            raise NonRetryableProviderError("WAHA_API_KEY is not configured for media download")
        url = self._media_url(source)
        try:
            async with httpx.AsyncClient(timeout=settings.waha_api_timeout_seconds) as client:
                response = await client.get(url, headers={"X-Api-Key": settings.waha_api_key})
        except httpx.HTTPError as exc:
            logger.warning("WAHA media download request failed: %s", exc)
            raise RetryableProviderError(f"WAHA media download request failed: {exc}") from None
        if response.status_code == 404:
            logger.warning("WAHA media %s is no longer available", source)
            return None
        if response.status_code >= 400:
            if response.status_code in (408, 429) or response.status_code >= 500:
                raise RetryableProviderError(f"WAHA media download failed with status {response.status_code}")
            raise NonRetryableProviderError(f"WAHA media download rejected with status {response.status_code}")
        return MediaDownload(
            content=response.content,
            mime_type=response.headers.get("content-type"),
            filename=None,
        )

    async def resolve_lid_contact(self, contact_id: str) -> dict[str, Any] | None:
        """Resolve a temporary ``@lid`` contact id to its real ``@c.us`` JID
        through the WAHA contacts API.

        WAHA often delivers group senders as temporary ``@lid`` ids instead of
        the real ``@c.us`` phone JID (WhatsApp privacy rollout). Its contacts
        endpoint can map the LID back: the returned payload contains the real
        ``id`` (e.g. ``8801XXXXXXXXX@c.us``) plus profile info. Returns the
        contact payload as a dict, or None when WAHA has no record for the id
        (404). Raises ``RetryableProviderError`` for transient failures and
        ``NonRetryableProviderError`` when the destination is not resolvable.
        """
        settings = self.settings
        if not settings.waha_api_key:
            raise NonRetryableProviderError("WAHA_API_KEY is not configured for contact lookup")
        if not settings.waha_session:
            raise NonRetryableProviderError("WAHA session is not configured for contact lookup")
        url = (
            f"{settings.waha_api_url.rstrip('/')}/api/{quote(settings.waha_session)}"
            f"/contacts/{quote(contact_id, safe='@')}"
        )
        try:
            async with httpx.AsyncClient(timeout=settings.waha_api_timeout_seconds) as client:
                response = await client.get(url, headers={"X-Api-Key": settings.waha_api_key})
        except httpx.HTTPError as exc:
            logger.warning("WAHA contact lookup request failed: %s", exc)
            raise RetryableProviderError(f"WAHA contact lookup request failed: {exc}") from None
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            if response.status_code in (408, 429) or response.status_code >= 500:
                raise RetryableProviderError(
                    f"WAHA contact lookup failed with status {response.status_code}"
                )
            raise NonRetryableProviderError(
                f"WAHA contact lookup rejected with status {response.status_code}"
            )
        try:
            data = response.json()
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
