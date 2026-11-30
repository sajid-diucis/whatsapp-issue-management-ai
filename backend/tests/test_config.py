"""Configuration loading tests."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_load_from_environment(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pass@localhost:5432/custom_db")
    settings = Settings()
    assert settings.app_env == "test"
    assert settings.database_url == "postgresql+asyncpg://user:pass@localhost:5432/custom_db"


def test_settings_have_safe_development_defaults(monkeypatch):
    # Remove env vars set by conftest so this exercises the true defaults.
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("JOB_MAX_ATTEMPTS", raising=False)
    monkeypatch.delenv("JOB_BACKOFF_BASE_SECONDS", raising=False)
    monkeypatch.delenv("JOB_BACKOFF_MAX_SECONDS", raising=False)
    settings = Settings()
    assert settings.app_name
    assert settings.app_env == "development"
    assert settings.database_url.startswith("postgresql+asyncpg://")
    assert settings.job_max_attempts == 5


def test_invalid_app_env_rejected(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    with pytest.raises(ValidationError):
        Settings()


def test_production_requires_explicit_database_url(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings()


def test_production_requires_webhook_secrets(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pass@db:5432/custom_db")
    monkeypatch.delenv("WEBHOOK_VERIFY_TOKEN", raising=False)
    monkeypatch.delenv("META_APP_SECRET", raising=False)
    with pytest.raises(ValidationError):
        Settings()