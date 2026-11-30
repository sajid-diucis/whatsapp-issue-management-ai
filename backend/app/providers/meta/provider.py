"""Meta Cloud API provider adapter (official WhatsApp Cloud API)."""

from typing import Any

from app.core.config import Settings
from app.providers.base import InboundMessage, NonRetryableProviderError, WhatsAppProvider
from app.providers.meta.parser import parse_meta_webhook
from app.providers.meta.security import verify_hub_request, verify_webhook_signature


class MetaCloudAPIProvider(WhatsAppProvider):
    name = "meta_cloud_api"

    def __init__(self, settings: Settings):
        self.settings = settings

    def verify_webhook_request(self, headers: Any, body: bytes) -> bool:
        signature = headers.get("x-hub-signature-256")
        return verify_webhook_signature(body, signature, self.settings.meta_app_secret)

    def validate_webhook_verification(self, mode: str | None, verify_token: str | None, challenge: str | None) -> bool:
        return verify_hub_request(mode, verify_token, challenge, self.settings.webhook_verify_token)

    def parse_webhook(self, payload: dict[str, Any]) -> list[InboundMessage]:
        return parse_meta_webhook(payload)

    async def send_text(
        self,
        chat_id: str,
        text: str,
        *,
        reply_to: str | None = None,
    ) -> str | None:
        """Outbound sending is not implemented for the Meta adapter yet.

        The official Cloud API requires a business-verified number and a
        different message endpoint; until it is added, any attempt to send is a
        permanent (non-retryable) failure.
        """
        raise NonRetryableProviderError("Meta Cloud API outbound sending is not implemented")