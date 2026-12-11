"""Operator endpoints for station registration and observations."""

from typing import Any
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, HTTPException

from app.stations.models import RegisteredStation, Registration, StationObservation
from app.stations.repository import find_station, register_station

router: APIRouter = APIRouter()


@router.post("/stations", status_code=201, response_model=RegisteredStation)
def register(data: Registration) -> RegisteredStation:
    """Atomically register a station and its connectors; reject duplicate OCPP identity."""
    station_id: UUID = uuid4()
    try:
        register_station(station_id, data.ocpp_identity, data.connectors)
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(409, "station OCPP identity already registered") from exc
    return RegisteredStation(
        id=station_id, ocpp_identity=data.ocpp_identity, connectors=data.connectors
    )


@router.get("/stations/{station_id}", response_model=StationObservation)
def station(station_id: str) -> StationObservation:
    """Return registration and last-known connection and connector observations."""
    try:
        station_uuid: UUID = UUID(station_id)
    except ValueError as exc:
        raise HTTPException(404, "station not found") from exc
    row: dict[str, Any] | None = find_station(station_uuid)
    if row is None:
        raise HTTPException(404, "station not found")
    return StationObservation.model_validate(row)
