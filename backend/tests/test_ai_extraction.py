"""M2.1 AI extraction tests: Groq provider (mocked), persistence, worker.

All Groq calls are mocked - no real API key is used or exercised here.
"""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from groq import APIConnectionError, APIStatusError, BadRequestError, RateLimitError

from app.ai.base import NonRetryableAIError, RetryableAIError
from app.ai.groq_provider import GroqProvider
from app.ai.schemas import ExtractionResult, Intent, Urgency
from app.core.config import Settings
from app.jobs.worker import run_once
from app.models import BackgroundJob, JobStatus, Message, MessageExtraction, MessageStatus
from sqlalchemy import select

GROQ_REQUEST = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def _completion(content: str):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


class _FakeCompletions:
    def __init__(self, handler, calls):
        self._handler = handler
        self._calls = calls

    async def create(self, **kwargs):
        self._calls.append(kwargs)
        return self._handler(**kwargs)


class _FakeChat:
    def __init__(self, handler, calls):
        self.completions = _FakeCompletions(handler, calls)


class _FakeClient:
    def __init__(self, handler, calls):
        self.chat = _FakeChat(handler, calls)


def _valid_payload(bangla: bool = False) -> str:
    if bangla:
        return (
            '{"is_issue": true, "issue_title": "\u0995\u09be\u09b0\u09c7\u09a8\u09cd\u099f \u09a8\u09c7\u0987", '
            '"problem_description": "\u0986\u09ae\u09be\u09a6\u09c7\u09b0 \u098f\u09b2\u09be\u0995\u09be\u09af\u09bc \u09e9 \u09a6\u09bf\u09a8 \u09a7\u09b0\u09c7 \u0995\u09be\u09b0\u09c7\u09a8\u09cd\u099f \u09a8\u09c7\u0987", '
            '"category": "\u09ac\u09bf\u09a6\u09cd\u09af\u09c1\u09ce", "location": "\u09ae\u09bf\u09b0\u09aa\u09c1\u09b0", "urgency": "high", '
            '"intent": "new_issue", "confidence": 0.92, '
            '"missing_information": null, "language": "bn"}'
        )
    return (
        '{"is_issue": true, "issue_title": "Street light not working", '
        '"problem_description": "The street light near the school is not working", '
        '"category": "lighting", "location": "near school", "urgency": "medium", '
        '"intent": "new_issue", "confidence": 0.9, '
        '"missing_information": null, "language": "en"}'
    )


def _provider(monkeypatch, handler, api_key="test-not-real-key") -> GroqProvider:
    calls: list[dict] = []

    def factory(**kwargs):
        return _FakeClient(handler, calls)

    monkeypatch.setattr("app.ai.groq_provider.AsyncGroq", factory)
    settings = Settings(groq_api_key=api_key, groq_model="qwen/qwen3.8-27b")
    provider = GroqProvider(settings)
    provider._client = factory()
    return provider


# --- provider: happy paths -------------------------------------------------


async def test_extracts_english_issue(monkeypatch):
    provider = _provider(monkeypatch, lambda **k: _completion(_valid_payload()))
    result = await provider.extract("The street light near the school is not working")
    assert result.is_issue is True
    assert result.issue_title == "Street light not working"
    assert result.intent == Intent.new_issue
    assert result.urgency == Urgency.medium
    assert result.location == "near school"
    assert 0.0 <= result.confidence <= 1.0
    assert result.language == "en"


async def test_extracts_bangla_issue(monkeypatch):
    provider = _provider(monkeypatch, lambda **k: _completion(_valid_payload(bangla=True)))
    result = await provider.extract("\u0986\u09ae\u09be\u09a6\u09c7\u09b0 \u098f\u09b2\u09be\u0995\u09be\u09af\u09bc \u09e9 \u09a6\u09bf\u09a8 \u09a7\u09b0\u09c7 \u0995\u09be\u09b0\u09c7\u09a8\u09cd\u099f \u09a8\u09c7\u0987")
    assert result.is_issue is True
    assert result.language == "bn"
    assert result.intent == Intent.new_issue


async def test_requests_json_response_format(monkeypatch):
    seen: list[dict] = []
    provider = _provider(
        monkeypatch,
        lambda **k: seen.append(k) or _completion(_valid_payload()),
    )
    await provider.extract("printer jammed")
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[0]["model"] == "qwen/qwen3.8-27b"
    assert seen[0]["temperature"] == 0


async def test_missing_location_is_null(monkeypatch):
    payload = (
        '{"is_issue": true, "issue_title": "Tap leaking", "problem_description": "kitchen tap leaks", '
        '"category": "plumbing", "location": null, "urgency": "low", "intent": "new_issue", '
        '"confidence": 0.8, "missing_information": "which flat", "language": "en"}'
    )
    provider = _provider(monkeypatch, lambda **k: _completion(payload))
    result = await provider.extract("kitchen tap leaks")
    assert result.location is None
    assert result.missing_information == "which flat"


async def test_json_inside_code_fence_is_parsed(monkeypatch):
    content = "```json\n" + _valid_payload() + "\n```"
    provider = _provider(monkeypatch, lambda **k: _completion(content))
    result = await provider.extract("street light broken")
    assert result.is_issue is True


async def test_unrelated_message_intent(monkeypatch):
    payload = (
        '{"is_issue": false, "issue_title": null, "problem_description": null, "category": null, '
        '"location": null, "urgency": "unknown", "intent": "unrelated", "confidence": 0.98, '
        '"missing_information": null, "language": "en"}'
    )
    provider = _provider(monkeypatch, lambda **k: _completion(payload))
    result = await provider.extract("Just sharing a photo of my lunch")
    assert result.is_issue is False
    assert result.intent == Intent.unrelated


# --- provider: error handling ---------------------------------------------


async def test_invalid_json_raises_non_retryable(monkeypatch):
    provider = _provider(monkeypatch, lambda **k: _completion("this is not json at all"))
    with pytest.raises(NonRetryableAIError):
        await provider.extract("anything")


async def test_validation_failure_raises_non_retryable(monkeypatch):
    bad = '{"is_issue": true, "confidence": 5.5, "intent": "unknown_value"}'
    provider = _provider(monkeypatch, lambda **k: _completion(bad))
    with pytest.raises(NonRetryableAIError):
        await provider.extract("anything")


async def test_empty_response_raises_non_retryable(monkeypatch):
    provider = _provider(monkeypatch, lambda **k: _completion(""))
    with pytest.raises(NonRetryableAIError):
        await provider.extract("anything")


async def test_rate_limit_raises_retryable(monkeypatch):
    def handler(**kwargs):
        raise RateLimitError("rate limited", response=httpx.Response(429, request=GROQ_REQUEST), body=None)

    provider = _provider(monkeypatch, handler)
    with pytest.raises(RetryableAIError):
        await provider.extract("anything")


async def test_server_error_raises_retryable(monkeypatch):
    def handler(**kwargs):
        raise APIStatusError("boom", response=httpx.Response(500, request=GROQ_REQUEST), body=None)

    provider = _provider(monkeypatch, handler)
    with pytest.raises(RetryableAIError):
        await provider.extract("anything")


async def test_connection_error_raises_retryable(monkeypatch):
    def handler(**kwargs):
        raise APIConnectionError(request=GROQ_REQUEST)

    provider = _provider(monkeypatch, handler)
    with pytest.raises(RetryableAIError):
        await provider.extract("anything")


async def test_response_format_rejection_falls_back(monkeypatch):
    calls: list[dict] = []

    def handler(**kwargs):
        calls.append(kwargs)
        if "response_format" in kwargs:
            raise BadRequestError(
                "response_format does not support type json_object for this model",
                response=httpx.Response(400, request=GROQ_REQUEST),
                body=None,
            )
        return _completion(_valid_payload())

    provider = _provider(monkeypatch, handler)
    result = await provider.extract("street light broken")
    assert result.is_issue is True
    assert len(calls) == 2
    assert calls[1].get("response_format") is None


async def test_missing_key_raises_non_retryable(monkeypatch):
    settings = Settings(groq_api_key="", groq_model="qwen/qwen3.8-27b")
    provider = GroqProvider(settings)
    with pytest.raises(NonRetryableAIError):
        await provider.extract("anything")


# --- worker integration (DB-backed) ---------------------------------------


class _FakeProvider:
    """Configurable stand-in; records every extraction call."""

    name = "groq"

    def __init__(self, result=None, error=None):
        self.result = result or ExtractionResult(
            is_issue=True,
            issue_title="Street light not working",
            problem_description="The street light near the school is not working",
            category="lighting",
            location="near school",
            urgency=Urgency.medium,
            intent=Intent.new_issue,
            confidence=0.9,
            language="en",
        )
        self.error = error
        self.calls: list[str] = []

    def model_name(self) -> str:
        return "fake-model"

    async def extract(self, text: str) -> ExtractionResult:
        self.calls.append(text)
        if self.error is not None:
            raise self.error
        return self.result


@pytest.fixture(autouse=True)
def _worker_uses_test_session_factory(db_session_factory, monkeypatch):
    import app.jobs.worker as worker

    monkeypatch.setattr(worker, "session_factory", db_session_factory)


@pytest.fixture()
async def _message_and_job(db_session_factory):
    async with db_session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id="wamid.ai1",
            sender_id="135081452671151@lid",
            channel_id="135081452671151@lid",
            channel_type="private",
            message_type="text",
            text="The street light near the school is not working",
            raw_payload={"type": "text"},
            processing_status=MessageStatus.queued,
        )
        session.add(message)
        await session.flush()
        message_id = message.id
        session.add(
            BackgroundJob(
                job_type="process_message",
                payload={"message_id": message_id},
                status=JobStatus.queued,
                attempts=0,
                max_attempts=3,
            )
        )
        await session.commit()
        return message_id


async def test_worker_persists_extraction_and_completes(db_session_factory, monkeypatch, _message_and_job):
    fake = _FakeProvider()
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)

    processed = await run_once(limit=5)
    assert processed == 1
    assert fake.calls == ["The street light near the school is not working"]

    async with db_session_factory() as session:
        message = await session.get(Message, _message_and_job)
        assert message.processing_status == MessageStatus.processed

        extraction = await session.scalar(
            select(MessageExtraction).where(MessageExtraction.message_id == _message_and_job)
        )
        assert extraction is not None
        assert extraction.provider == "groq"
        assert extraction.model == "fake-model"
        assert extraction.intent == "new_issue"
        assert extraction.urgency == "medium"
        assert extraction.location == "near school"
        assert extraction.confidence == 0.9
        assert extraction.raw_response["issue_title"] == "Street light not working"

        job = await session.scalar(select(BackgroundJob).where(BackgroundJob.job_type == "process_message"))
        assert job.status == JobStatus.done


async def test_worker_noise_message_skips_ai(db_session_factory, monkeypatch):
    fake = _FakeProvider()
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)
    async with db_session_factory() as session:
        message = Message(
            provider="waha",
            provider_message_id="wamid.noise1",
            message_type="text",
            text="Good morning everyone!",
            raw_payload={},
            processing_status=MessageStatus.queued,
        )
        session.add(message)
        await session.flush()
        message_id = message.id
        session.add(
            BackgroundJob(
                job_type="process_message",
                payload={"message_id": message_id},
                status=JobStatus.queued,
                attempts=0,
                max_attempts=3,
            )
        )
        await session.commit()

    processed = await run_once(limit=5)
    assert processed == 1
    assert fake.calls == []  # AI must not be called for unambiguous noise

    async with db_session_factory() as session:
        extraction = await session.scalar(
            select(MessageExtraction).where(MessageExtraction.message_id == message_id)
        )
        assert extraction is not None
        assert extraction.intent == "unrelated"
        assert extraction.is_issue is False
        assert extraction.provider is None


async def test_worker_permanent_failure_marks_message_failed(db_session_factory, monkeypatch, _message_and_job):
    fake = _FakeProvider(error=NonRetryableAIError("AI returned invalid JSON"))
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)

    processed = await run_once(limit=5)
    assert processed == 0

    async with db_session_factory() as session:
        job = await session.scalar(select(BackgroundJob).where(BackgroundJob.job_type == "process_message"))
        assert job.status == JobStatus.failed
        assert "invalid JSON" in job.last_error

        message = await session.get(Message, _message_and_job)
        assert message.processing_status == MessageStatus.failed
        assert message.error_info is not None


async def test_worker_retries_transient_then_succeeds(db_session_factory, monkeypatch, _message_and_job):
    fake_provider = _FakeProvider()
    attempts = {"n": 0}

    class Flaky:
        name = "groq"

        def model_name(self):
            return "flaky-model"

        async def extract(self, text):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RetryableAIError("Groq rate limit")
            return fake_provider.result

    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: Flaky())

    processed = await run_once(limit=5)
    assert processed == 0  # transient failure -> requeued, not completed

    await asyncio.sleep(0.15)  # let the small test backoff elapse

    processed = await run_once(limit=5)
    assert processed == 1

    async with db_session_factory() as session:
        job = await session.scalar(select(BackgroundJob).where(BackgroundJob.job_type == "process_message"))
        assert job.status == JobStatus.done
        assert job.attempts == 2
        message = await session.get(Message, _message_and_job)
        assert message.processing_status == MessageStatus.processed


async def test_duplicate_jobs_do_not_create_duplicate_extractions(db_session_factory, monkeypatch, _message_and_job):
    fake = _FakeProvider()
    monkeypatch.setattr("app.jobs.worker.get_ai_provider", lambda: fake)

    async with db_session_factory() as session:
        session.add(
            BackgroundJob(
                job_type="process_message",
                payload={"message_id": _message_and_job},
                status=JobStatus.queued,
                attempts=0,
                max_attempts=3,
            )
        )
        await session.commit()

    processed = await run_once(limit=10)
    assert processed == 2  # both jobs complete, but only one extraction happens

    async with db_session_factory() as session:
        rows = (await session.execute(
            select(MessageExtraction).where(MessageExtraction.message_id == _message_and_job)
        )).all()
        assert len(rows) == 1
        assert fake.calls == ["The street light near the school is not working"]