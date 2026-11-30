"""FastAPI application entry point.

Run with: `uvicorn app.main:app --reload` from the `backend/` directory.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.v1.router import api_router
from app.api.v1.endpoints import health
from app.core.config import get_settings
from app.core.logging import setup_logging

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()
    setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        logger.info("Starting %s (env=%s)", settings.app_name, settings.app_env)
        yield
        logger.info("Shutdown complete")

    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    # The dashboard normally proxies /api/* server-side (same-origin), so no
    # CORS is needed for that path. For direct browser calls from an approved
    # dashboard origin (configured admin_cors_origins), allow credentials so
    # the httpOnly session cookie works; SameSite=Lax keeps cross-site
    # requests safe, and require_same_origin protects state-changing routes.
    if settings.admin_cors_origin_list:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.admin_cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["*"],
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request, exc):
        logger.exception("Unhandled error while serving %s %s", request.method, request.url.path)
        # Never leak internal details to API consumers.
        return JSONResponse(status_code=500, content={"detail": "internal server error"})

    @application.middleware("http")
    async def limit_webhook_payload_size(request, call_next):
        if request.method == "POST" and request.url.path.startswith("/api/v1/webhooks"):
            content_length = request.headers.get("content-length")
            try:
                if content_length and int(content_length) > settings.max_webhook_bytes:
                    return JSONResponse(status_code=413, content={"detail": "payload too large"})
            except ValueError:
                pass  # malformed header: let the endpoint handle it
        return await call_next(request)

    application.include_router(health.router)
    application.include_router(api_router, prefix="/api/v1")
    return application


app = create_app()