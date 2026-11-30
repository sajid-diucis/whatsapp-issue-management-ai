"""AI provider abstraction for structured extraction.

The message-processing pipeline depends only on this module's
``AIModelProvider`` interface, so the underlying provider (Groq today, another
vendor later) can be replaced without touching the pipeline, worker, or
persistence code.
"""

import logging
from abc import ABC, abstractmethod

from app.ai.schemas import DuplicateVerdict, ExtractionResult, IssueCandidate

logger = logging.getLogger(__name__)


class AIProviderError(Exception):
    """Base class for AI provider failures."""


class RetryableAIError(AIProviderError):
    """Transient failure (timeout, rate limit, 5xx): the job should be retried."""


class NonRetryableAIError(AIProviderError):
    """Permanent failure (bad key, invalid response): retrying will not help."""


class AIModelProvider(ABC):
    """Interface implemented by AI providers (structured extraction today)."""

    name: str
    """Provider identifier persisted with extraction results (e.g. "groq")."""

    def model_name(self) -> str | None:
        """Return the model identifier used by this provider, if applicable."""
        return None

    @abstractmethod
    async def extract(self, text: str) -> ExtractionResult:
        """Extract structured issue information from a chat message.

        Raises ``RetryableAIError`` for transient failures and
        ``NonRetryableAIError`` for permanent ones. Every response is
        validated against ``ExtractionResult`` before it is returned.
        """
    async def judge_duplicates(
        self, report: ExtractionResult, candidates: list[IssueCandidate]
    ) -> list[DuplicateVerdict] | None:
        """Best-effort duplicate judgment of a new report against open issues.

        Returns one verdict per candidate, or None when this provider has no
        semantic duplicate judgment (the pipeline then only uses the
        conservative near-exact lexical path). Providers that can (Groq)
        override this with a single structured LLM call. It is always
        best-effort: a failure never blocks or corrupts message processing.
        """
        return None
