"""Internal HTTP endpoints for the charging-session service."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query

from common.db import connect
from common.limits import OCPP_ID_TAG_MAX_LENGTH, POSTGRES_INTEGER_MAX
from session_service import service
from session_service.models import (
    ChargingTag,
    ChargingTagView,
    MeterUpdate,
    SessionView,
    StartSession,
    StopSession,
)

router: APIRouter = APIRouter()


@router.put(path="/charging-tags", response_model=ChargingTagView)
def set_charging_tag(data: ChargingTag) -> ChargingTagView:
    """Create or update a permission only at the caller's observed version."""
    with connect() as conn:
        row: dict[str, Any] | None
        if data.expected_version == 0:
            row = conn.execute(
                query="INSERT INTO charging_tags (id_tag, active, version) VALUES (%s, %s, 1) "
                "ON CONFLICT (lower(id_tag)) DO NOTHING RETURNING id_tag, active, version",
                params=(data.id_tag, data.active),
            ).fetchone()
        else:
            row = conn.execute(
                query="UPDATE charging_tags SET active = %s, version = version + 1 "
                "WHERE lower(id_tag) = lower(%s) AND version = %s "
                "RETURNING id_tag, active, version",
                params=(data.active, data.id_tag, data.expected_version),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=409, detail="charging tag version conflict")
        return ChargingTagView.model_validate(obj=row)


@router.get(path="/charging-tags", response_model=ChargingTagView)
def get_charging_tag(
    id_tag: Annotated[str, Query(min_length=1, max_length=OCPP_ID_TAG_MAX_LENGTH)],
) -> ChargingTagView:
    """Return a permission's current state and version."""
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            query="SELECT id_tag, active, version FROM charging_tags "
            "WHERE lower(id_tag) = lower(%s)",
            params=(id_tag,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="charging tag not found")
    return ChargingTagView.model_validate(obj=row)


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
        Query(gt=0, le=POSTGRES_INTEGER_MAX, description="Continue before this transaction ID."),
    ] = None,
) -> list[SessionView]:
    """Return a page of station sessions, newest transaction ID first."""
    return service.list_sessions(
        station_id=station_id, state=state, before_transaction_id=before_transaction_id
    )
