"""Compose the internal charging-session service."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool

from common.logging import configure_logging
from migrations.runner import migrate
from session_service.api import router


def initialize() -> None:
    """Apply pending migrations for the session-owned schema."""
    migrate(service="session")


@asynccontextmanager
async def session_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Ensure session storage is ready before accepting requests."""
    configure_logging()
    await run_in_threadpool(func=initialize)
    yield


app: FastAPI = FastAPI(title="Charging session service", lifespan=session_lifespan)
app.include_router(router=router)
