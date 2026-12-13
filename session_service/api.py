"""Internal HTTP endpoints for the charging-session service."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query

from session_service import service
from session_service.models import MeterUpdate, SessionView, StartSession, StopSession

router: APIRouter = APIRouter()


@router.get(path="/health/ready")
def ready() -> dict[str, str]:
    """Report whether the session database is available."""
    return service.ready()


@router.post(path="/sessions", status_code=201, response_model=SessionView)
def start(
    data: StartSession,
    operation_id: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> SessionView:
    """Start a charging session using an optional internal idempotency key."""
    return service.start(data=data, operation_id=operation_id)


@router.post(path="/sessions/{transaction_id}/readings", response_model=SessionView)
def add_readings(
    transaction_id: int,
    data: MeterUpdate,
    operation_id: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> SessionView:
    """Add a batch of readings to a station-owned session."""
    return service.add_readings(transaction_id=transaction_id, data=data, operation_id=operation_id)


@router.post(path="/sessions/{transaction_id}/stop", response_model=SessionView)
def stop(
    transaction_id: int,
    data: StopSession,
    operation_id: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> SessionView:
    """Stop a session with its final meter reading."""
    return service.stop(transaction_id=transaction_id, data=data, operation_id=operation_id)


@router.get(path="/sessions/{transaction_id}", response_model=SessionView)
def get_session(transaction_id: int) -> SessionView:
    """Return the session for a transaction ID."""
    return service.get_session(transaction_id=transaction_id)


@router.get(path="/stations/{station_id}/sessions", response_model=list[SessionView])
def list_sessions(
    station_id: UUID,
    state: Annotated[
        Literal["active", "completed"] | None,
        Query(description="Filter by authoritative session state."),
    ] = None,
    before_transaction_id: Annotated[
        int | None,
        Query(gt=0, le=2_147_483_647, description="Continue before this transaction ID."),
    ] = None,
) -> list[SessionView]:
    """Return a page of station sessions, newest transaction ID first."""
    return service.list_sessions(
        station_id=station_id, state=state, before_transaction_id=before_transaction_id
    )
