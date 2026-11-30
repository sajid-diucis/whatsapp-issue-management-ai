"""AI layer: provider abstraction, Groq adapter, noise filter, and schemas.

Exposes the small surface the rest of the system uses:
``get_ai_provider()`` for the worker pipeline and ``is_noise`` for the
deterministic pre-filter.
"""

import logging

from app.ai.base import (
    AIProviderError,
    AIModelProvider,
    NonRetryableAIError,
    RetryableAIError,
)
from app.ai.groq_provider import GroqProvider
from app.ai.noise_filter import is_noise
from app.ai.schemas import ExtractionResult, Intent, Urgency
from app.core.config import get_settings

logger = logging.getLogger(__name__)

__all__ = [
    "AIProviderError",
    "AIModelProvider",
    "ExtractionResult",
    "GroqProvider",
    "Intent",
    "NonRetryableAIError",
    "RetryableAIError",
    "Urgency",
    "get_ai_provider",
    "is_noise",
]

_provider_instance: AIModelProvider | None = None


def get_ai_provider() -> AIModelProvider:
    """Return the process-wide AI provider singleton (lazy)."""
    global _provider_instance
    if _provider_instance is None:
        _provider_instance = GroqProvider(get_settings())
    return _provider_instance