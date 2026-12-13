"""Operator endpoints for station registration and observations."""

from typing import Annotated, Any
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, HTTPException, Query

from app.stations.models import RegisteredStation, Registration, StationObservation, StationPage
from app.stations.repository import find_station, list_stations, register_station

router: APIRouter = APIRouter()


@router.get(path="/stations", response_model=StationPage)
def stations(
    limit: Annotated[int, Query(ge=1, le=100, description="Maximum stations per page.")] = 50,
    after_id: Annotated[UUID | None, Query(description="Continue after this station UUID.")] = None,
) -> StationPage:
    """List registered stations with their last-known observations."""
    rows: list[dict[str, Any]]
    next_after: UUID | None
    rows, next_after = list_stations(after_id=after_id, limit=limit)
    return StationPage(
        stations=[StationObservation.model_validate(obj=row) for row in rows], next_after=next_after
    )


@router.post(path="/stations", status_code=201, response_model=RegisteredStation)
def register(data: Registration) -> RegisteredStation:
    """Atomically register a station and its connectors; reject duplicate OCPP identity."""
    station_id: UUID = uuid4()
    try:
        register_station(
            station_id=station_id, ocpp_identity=data.ocpp_identity, connectors=data.connectors
        )
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(
            status_code=409, detail="station OCPP identity already registered"
        ) from exc
    return RegisteredStation(
        id=station_id, ocpp_identity=data.ocpp_identity, connectors=data.connectors
    )


@router.get(path="/stations/{station_id}", response_model=StationObservation)
def station(station_id: str) -> StationObservation:
    """Return registration and last-known connection and connector observations."""
    try:
        station_uuid: UUID = UUID(station_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid Station ID: {station_id}") from exc
    row: dict[str, Any] | None = find_station(station_id=station_uuid)
    if row is None:
        raise HTTPException(status_code=404, detail="station not found")
    return StationObservation.model_validate(obj=row)
