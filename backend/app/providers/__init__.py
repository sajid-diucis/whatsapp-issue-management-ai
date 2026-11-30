"""Provider registry: construct the right provider adapter for a name."""

from app.core.config import Settings
from app.providers.base import WhatsAppProvider
from app.providers.meta.provider import MetaCloudAPIProvider
from app.providers.waha.provider import WAHAProvider

__all__ = ["MetaCloudAPIProvider", "WAHAProvider", "get_whatsapp_provider"]


def get_whatsapp_provider(name: str, settings: Settings) -> WhatsAppProvider:
    """Return a provider adapter by name ("waha" or "meta_cloud_api").

    Used by the worker for outbound delivery; raises ValueError for unknown
    providers so misconfiguration fails loudly instead of silently.
    """
    if name == WAHAProvider.name:
        return WAHAProvider(settings)
    if name == MetaCloudAPIProvider.name:
        return MetaCloudAPIProvider(settings)
    raise ValueError(f"unknown whatsapp provider: {name}")