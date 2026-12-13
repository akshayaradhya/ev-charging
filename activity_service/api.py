"""Operator-facing endpoints for the session activity projection."""

from uuid import UUID

from fastapi import APIRouter

from activity_service.models import Activity
from activity_service.repository import list_activity

router: APIRouter = APIRouter()


@router.get(path="/stations/{station_id}/activity", response_model=list[Activity])
def activity(station_id: UUID) -> list[Activity]:
    """Return up to 100 recently processed lifecycle events for a station."""
    return list_activity(station_id=station_id)
