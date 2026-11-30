"""Aggregation point for versioned v1 API routers."""

from fastapi import APIRouter

from app.api.v1.endpoints import issues, webhooks
from app.api.v1.endpoints.admin import admin_router

api_router = APIRouter()
api_router.include_router(webhooks.router)
api_router.include_router(issues.router)
api_router.include_router(admin_router)