from fastapi import APIRouter

from app.api.routes import items, login, private, users, utils
from app.api.routes import (
    audit_events,
    conversations,
    dashboard,
    tags,
    triage_feedback,
    triage_usage,
)
from app.core.config import settings

api_router = APIRouter()
api_router.include_router(login.router)
api_router.include_router(users.router)
api_router.include_router(utils.router)
api_router.include_router(items.router)
api_router.include_router(conversations.router)
api_router.include_router(dashboard.router)
api_router.include_router(audit_events.router)
api_router.include_router(tags.router)
api_router.include_router(triage_feedback.router)
api_router.include_router(triage_usage.router)


if settings.FASTAPI_ENV == "development":
    api_router.include_router(private.router)
