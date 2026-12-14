"""Compose the operator API and the locally scoped OCPP gateway."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool

from app.db import initialize
from app.ocpp.transport import router as ocpp_router
from app.sessions.api import router as session_router
from app.stations.activity import router as activity_router
from app.stations.api import router as station_router
from common.db import readiness
from common.logging import configure_logging


@asynccontextmanager
async def gateway_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize storage and invalidate connection state from an earlier process."""
    configure_logging()
    await run_in_threadpool(func=initialize)
    yield


app: FastAPI = FastAPI(lifespan=gateway_lifespan)
app.include_router(router=station_router)
app.include_router(router=activity_router)
app.include_router(router=session_router)
app.include_router(router=ocpp_router)


@app.get(path="/health/ready", include_in_schema=False)
def ready() -> dict[str, str]:
    """Report whether this service can query its database."""
    return readiness()
