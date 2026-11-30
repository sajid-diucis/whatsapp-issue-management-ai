"""Liveness and readiness endpoints.

- `/health` reports that the process is up (no dependencies).
- `/ready` verifies database connectivity and returns 503 when unavailable.
"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.database import check_database

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict:
    """Liveness: the service process is running and accepting requests."""
    return {"status": "ok"}


@router.get("/ready")
async def ready():
    """Readiness: the service can depend on the database."""
    if await check_database():
        return {"status": "ok", "database": "ok"}
    return JSONResponse(
        status_code=503,
        content={"status": "unavailable", "database": "unavailable"},
    )