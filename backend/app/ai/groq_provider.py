"""Groq AI provider adapter (OpenAI-compatible REST API via the ``groq`` SDK).

Uses the configured ``GROQ_API_KEY``; the key is never logged. Requests
structured JSON (``response_format={"type": "json_object"}`` when the model
accepts it) and validates every response against ``ExtractionResult`` before
returning it. Malformed or invalid responses become ``NonRetryableAIError``;
transient transport/rate-limit/5xx failures become ``RetryableAIError`` so the
job queue can retry them with backoff.
"""

import json
import logging
import re

from groq import (
    APIConnectionError,
    APIError,
    APIStatusError,
    AsyncGroq,
    BadRequestError,
)

from app.ai.base import AIProviderError, AIModelProvider, NonRetryableAIError, RetryableAIError
from app.ai.prompt import build_duplicate_messages, build_messages
from app.ai.schemas import DuplicateVerdict, ExtractionResult, IssueCandidate
from app.core.config import Settings

logger = logging.getLogger(__name__)


def _extract_json(text: str) -> dict:
    """Return the first JSON object embedded in ``text`` or raise ValueError."""
    candidate = text.strip()
    candidate = re.sub(r"^```(?:json)?\s*", "", candidate)
    candidate = re.sub(r"\s*```$", "", candidate)
    try:
        value = json.loads(candidate)
    except ValueError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        value = json.loads(candidate[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


class GroqProvider(AIModelProvider):
    """Structured issue extraction via the Groq API."""

    name = "groq"

    def __init__(self, settings: Settings):
        self.settings = settings
        self._client: AsyncGroq | None = None

    @property
    def client(self) -> AsyncGroq:
        if self._client is None:
            api_key = self.settings.groq_api_key
            if not api_key:
                raise NonRetryableAIError("GROQ_API_KEY is not configured")
            self._client = AsyncGroq(
                api_key=api_key,
                timeout=self.settings.groq_timeout_seconds,
                max_retries=self.settings.groq_retries,
            )
        return self._client

    def model_name(self) -> str:
        return self.settings.groq_model

    async def extract(self, text: str) -> ExtractionResult:
        if not text or not text.strip():
            raise NonRetryableAIError("cannot extract from an empty message")
        content = await self._complete(build_messages(text))
        try:
            data = _extract_json(content)
        except (ValueError, json.JSONDecodeError) as exc:
            raise NonRetryableAIError(f"AI returned invalid JSON: {exc}") from None
        try:
            return ExtractionResult.model_validate(data)
        except Exception as exc:  # pydantic.ValidationError
            raise NonRetryableAIError(f"AI output failed validation: {exc}") from None

    async def judge_duplicates(
        self, report: ExtractionResult, candidates: list[IssueCandidate]
    ) -> list[DuplicateVerdict] | None:
        """Semantic duplicate judgment via one structured Groq call.

        The model compares the new report against every candidate issue in a
        single request. Any malformed or invalid response is treated as "no
        signal" (the caller then conservatively creates a new issue); it is
        never allowed to corrupt or block message processing.
        """
        if not candidates:
            return []
        content = await self._complete(build_duplicate_messages(report, candidates))
        try:
            data = _extract_json(content)
            raw = data.get("verdicts")
            if not isinstance(raw, list):
                raise ValueError("Judge response missing a \"verdicts\" list")
            verdicts = [DuplicateVerdict.model_validate(item) for item in raw]
        except Exception as exc:  # noqa: BLE001 - best-effort by design
            logger.warning("Duplicate judge output invalid (%s): %s", type(exc).__name__, exc)
            return []
        known = {cand.issue_id for cand in candidates}
        return [v for v in verdicts if v.issue_id in known]


    async def _complete(self, messages: list[dict]) -> str:
        try:
            completion = await self.client.chat.completions.create(
                model=self.settings.groq_model,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0,
                max_tokens=self.settings.groq_max_tokens,
            )
        except BadRequestError as exc:
            # Some models reject response_format; retry once with a plain request.
            if "response_format" in str(exc) or "json_object" in str(exc):
                logger.warning("Groq rejected response_format; retrying a plain request")
                completion = await self.client.chat.completions.create(
                    model=self.settings.groq_model,
                    messages=messages,
                    temperature=0,
                    max_tokens=self.settings.groq_max_tokens,
                )
            else:
                raise NonRetryableAIError(f"Groq rejected the request: {exc}") from None
        except APIStatusError as exc:
            if exc.status_code in (408, 429) or exc.status_code >= 500:
                raise RetryableAIError(f"Groq API error {exc.status_code}: {exc}") from None
            raise NonRetryableAIError(f"Groq API error {exc.status_code}: {exc}") from None
        except APIConnectionError as exc:
            raise RetryableAIError(f"Groq connection error: {exc}") from None
        except APIError as exc:
            raise RetryableAIError(f"Groq API error: {exc}") from None
        except AIProviderError:
            raise  # never re-classify our own errors
        except Exception as exc:  # noqa: BLE001 - unknown SDK errors are transient
            raise RetryableAIError(f"Unexpected Groq error: {exc}") from None

        message = completion.choices[0].message if completion.choices else None
        content = (message.content or "") if message is not None else ""
        if not content:
            raise NonRetryableAIError("Groq returned an empty response")
        return content