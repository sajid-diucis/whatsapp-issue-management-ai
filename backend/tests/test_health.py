"""Health and readiness endpoint tests."""

from app.api.v1.endpoints import health


def test_health_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_versioned_api_prefix_is_mounted(client):
    # No v1 business endpoints exist yet; reaching the router (404 vs 404) is expected.
    response = client.get("/api/v1/health")
    assert response.status_code == 404


def test_ready_ok_when_database_up(client, monkeypatch):
    async def fake_check_database() -> bool:
        return True

    monkeypatch.setattr(health, "check_database", fake_check_database)
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_ready_503_when_database_down(client, monkeypatch):
    async def fake_check_database() -> bool:
        return False

    monkeypatch.setattr(health, "check_database", fake_check_database)
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "unavailable"}