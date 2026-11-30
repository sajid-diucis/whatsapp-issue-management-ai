"""Shared pytest fixtures and test environment.

Test settings are configured before importing the application so the cached
Settings and module-level engine use the test database. The default test DB
is SQLite (aiosqlite, file-backed); set TEST_DATABASE_URL to a PostgreSQL URL
to run the full suite (SKIP LOCKED concurrency tests require PostgreSQL).
"""

import os
import tempfile

_TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "sqlite+aiosqlite:///" + os.path.join(tempfile.gettempdir(), "whatsapp_ai_test.db"),
)
os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = _TEST_DATABASE_URL
os.environ.setdefault("WEBHOOK_VERIFY_TOKEN", "test-verify-token")
os.environ.setdefault("META_APP_SECRET", "test-app-secret")
os.environ.setdefault("WAHA_WEBHOOK_SECRET", "test-waha-secret")
os.environ.setdefault("JOB_MAX_ATTEMPTS", "3")
os.environ.setdefault("JOB_BACKOFF_BASE_SECONDS", "0.05")
os.environ.setdefault("JOB_BACKOFF_MAX_SECONDS", "0.2")
os.environ.setdefault("MAX_WEBHOOK_BYTES", "1024")
# Outbound notifications are opt-in; keep tests hermetic so a host `.env`
# with them enabled cannot make worker tests hit a real WhatsApp gateway.
os.environ.setdefault("WHATSAPP_ACK_ENABLED", "false")
os.environ.setdefault("WHATSAPP_RESOLUTION_NOTIFY_ENABLED", "false")
os.environ.setdefault("WHATSAPP_ADMIN_DM_ENABLED", "false")
os.environ.setdefault("GUEST_LOGIN_ENABLED", "false")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_db
from app.core.config import get_settings
from app.core.database import Base
from app.main import create_app

get_settings.cache_clear()
settings = get_settings()
IS_POSTGRES = settings.database_url.startswith("postgresql")

engine = create_async_engine(settings.database_url, poolclass=NullPool)
TestSessionFactory = async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture(scope="session", autouse=True)
async def _database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()
    # The worker under test uses the module-level app engine (app.core.database);
    # dispose its pooled connections before the session event loop closes.
    from app.core.database import engine as app_engine

    await app_engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_tables(_database):
    # Recreate the schema per test so nothing leaks across tests (no row-id
    # reuse on SQLite, no orphaned rows). SQLite cannot reset its rowid
    # watermark after DELETE, so drop_all/create_all is the reliable reset.
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)


@pytest.fixture()
def db_session_factory():
    return TestSessionFactory


@pytest.fixture()
async def db_session(db_session_factory):
    async with db_session_factory() as session:
        yield session


@pytest.fixture()
def client():
    application = create_app()

    async def override_get_db():
        async with TestSessionFactory() as session:
            yield session

    application.dependency_overrides[get_db] = override_get_db
    with TestClient(application) as test_client:
        yield test_client


def postgres_required():
    """Marker: test requires PostgreSQL semantics (e.g. FOR UPDATE SKIP LOCKED)."""
    return pytest.mark.skipif(not IS_POSTGRES, reason="requires PostgreSQL")