"""M5.1 LID -> real phone resolution tests (WAHA contacts API)."""

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.jobs.worker import _run_lid_resolution
from app.models import Reporter
from app.providers.base import RetryableProviderError
from app.services.reporters import resolve_lid_phone, upsert_reporter


class _FakeWahaProvider:
    name = "waha"

    def __init__(self, result, raises=None):
        self.result = result
        self.raises = raises
        self.calls = []

    async def resolve_lid_contact(self, contact_id):
        self.calls.append(contact_id)
        if self.raises is not None:
            raise self.raises
        return self.result


def _settings(**overrides):
    base = dict(
        waha_api_key="test-key",
        waha_api_url="http://localhost:3000",
        waha_session="default",
        whatsapp_ack_enabled=False,
        whatsapp_resolution_notify_enabled=False,
        whatsapp_admin_dm_enabled=False,
    )
    base.update(overrides)
    return Settings(**base)


async def _lid_reporter(db_session, jid="135081452671151@lid", name="MD SAJID Hossain"):
    reporter = await upsert_reporter(db_session, sender_id=jid, sender_name=name)
    await db_session.commit()
    return reporter


async def test_resolve_lid_sets_real_phone(db_session, monkeypatch):
    reporter = await _lid_reporter(db_session)
    fake = _FakeWahaProvider({"id": "8801602387483@c.us", "pushname": "MD SAJID Hossain"})
    monkeypatch.setattr("app.services.reporters.get_whatsapp_provider", lambda name, settings: fake)

    ok = await resolve_lid_phone(db_session, reporter, _settings())
    await db_session.commit()

    assert ok is True
    assert fake.calls == ["135081452671151@lid"]
    assert reporter.resolved_jid == "8801602387483@c.us"
    assert reporter.resolved_phone == "8801602387483"
    assert reporter.phone_normalized == "8801602387483"
    assert reporter.resolved_at is not None
    assert reporter.resolve_error is None
    # The LID stays as identity; only the display phone is updated.
    assert reporter.whatsapp_jid == "135081452671151@lid"


async def test_resolve_skips_already_resolved(db_session, monkeypatch):
    reporter = await _lid_reporter(db_session)
    reporter.resolved_jid = "8801602387483@c.us"
    reporter.resolved_phone = "8801602387483"
    await db_session.commit()
    fake = _FakeWahaProvider({"id": "8801602387483@c.us"})
    monkeypatch.setattr("app.services.reporters.get_whatsapp_provider", lambda name, settings: fake)

    ok = await resolve_lid_phone(db_session, reporter, _settings())
    assert ok is False
    assert fake.calls == []


async def test_resolve_skips_phone_jid(db_session, monkeypatch):
    reporter = await upsert_reporter(db_session, sender_id="8801711111111@c.us", sender_name="Rahim")
    await db_session.commit()
    fake = _FakeWahaProvider({"id": "8801711111111@c.us"})
    monkeypatch.setattr("app.services.reporters.get_whatsapp_provider", lambda name, settings: fake)

    ok = await resolve_lid_phone(db_session, reporter, _settings())
    assert ok is False
    assert fake.calls == []


async def test_resolve_records_error_when_contact_not_found(db_session, monkeypatch):
    reporter = await _lid_reporter(db_session)
    fake = _FakeWahaProvider(None)
    monkeypatch.setattr("app.services.reporters.get_whatsapp_provider", lambda name, settings: fake)

    ok = await resolve_lid_phone(db_session, reporter, _settings())
    await db_session.commit()

    assert ok is False
    assert reporter.resolve_error == "not-found"
    assert reporter.resolved_jid is None


async def test_resolve_failure_never_raises(db_session, monkeypatch):
    reporter = await _lid_reporter(db_session)
    fake = _FakeWahaProvider(None, raises=RetryableProviderError("boom"))
    monkeypatch.setattr("app.services.reporters.get_whatsapp_provider", lambda name, settings: fake)

    ok = await resolve_lid_phone(db_session, reporter, _settings())
    await db_session.commit()

    assert ok is False
    assert reporter.resolve_error is not None
    assert reporter.resolved_jid is None


async def test_worker_sweep_resolves_lid_reporters(db_session, db_session_factory, monkeypatch):
    await _lid_reporter(db_session)
    await _lid_reporter(db_session, jid="143559617437821@lid", name="~Samara~")
    fake = _FakeWahaProvider({"id": "8801325123480@c.us", "name": "My Oxygen"})
    monkeypatch.setattr("app.services.reporters.get_whatsapp_provider", lambda name, settings: fake)
    monkeypatch.setattr("app.jobs.worker.session_factory", db_session_factory)
    monkeypatch.setattr("app.jobs.worker.get_settings", lambda: _settings())

    resolved = await _run_lid_resolution()

    assert resolved == 2
    async with db_session_factory() as session:
        rows = (await session.scalars(select(Reporter).order_by(Reporter.id))).all()
        assert [r.resolved_phone for r in rows] == ["8801325123480", "8801325123480"]
        assert all(r.resolve_error is None for r in rows)
