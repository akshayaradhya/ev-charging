"""Compose the operator-facing session activity service."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool

from activity_service.api import router
from common.db import readiness
from common.logging import configure_logging
from migrations.runner import migrate


def initialize() -> None:
    """Apply pending migrations for the activity-owned schema."""
    migrate(service="activity")


@asynccontextmanager
async def activity_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Ensure activity storage is ready before accepting requests."""
    configure_logging()
    await run_in_threadpool(func=initialize)
    yield


app: FastAPI = FastAPI(title="Session activity service", lifespan=activity_lifespan)
app.include_router(router=router)


@app.get(path="/health/ready", include_in_schema=False)
def ready() -> dict[str, str]:
    """Report whether this service can query its database."""
    return readiness()
