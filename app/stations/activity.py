"""Proxy the station activity projection through the operator API."""

import os
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import TypeAdapter, ValidationError

from app.stations.models import ActivityObservation

router: APIRouter = APIRouter()
ACTIVITY_SERVICE_URL: str = os.environ.get("ACTIVITY_SERVICE_URL", "http://activity:8002")
ACTIVITY_LIST: TypeAdapter[list[ActivityObservation]] = TypeAdapter(list[ActivityObservation])


@router.get(path="/stations/{station_id}/activity", response_model=list[ActivityObservation])
async def station_activity(station_id: UUID) -> list[ActivityObservation]:
    """Return up to 100 eventually consistent activity events for a station."""
    try:
        async with httpx.AsyncClient(base_url=ACTIVITY_SERVICE_URL, timeout=5.0) as client:
            response: httpx.Response = await client.get(url=f"/stations/{station_id}/activity")
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="activity service unavailable") from exc
    if not response.is_success:
        raise HTTPException(status_code=502, detail="activity service failed")
    try:
        return ACTIVITY_LIST.validate_json(response.content)
    except ValidationError as exc:
        raise HTTPException(
            status_code=502, detail="activity service returned invalid data"
        ) from exc
