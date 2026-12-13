"""Operator endpoints that proxy authoritative session views."""

from typing import Annotated, Any, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import TypeAdapter, ValidationError

from app.sessions.client import SESSION_SERVICE_URL
from app.sessions.models import SessionObservation

router: APIRouter = APIRouter()
SESSION_LIST: TypeAdapter[list[SessionObservation]] = TypeAdapter(list[SessionObservation])


@router.get(path="/sessions/{transaction_id}")
async def get_session(transaction_id: int) -> dict[str, Any]:
    """Proxy the authoritative session view to an operator."""
    try:
        async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
            response: httpx.Response = await client.get(url=f"/sessions/{transaction_id}")
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="session service unavailable") from exc
    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="session not found")
    if response.is_error:
        raise HTTPException(status_code=502, detail="session service failed")
    body: dict[str, Any] = response.json()
    return body


@router.get(path="/stations/{station_id}/sessions", response_model=list[SessionObservation])
async def list_sessions(
    station_id: UUID,
    state: Annotated[
        Literal["active", "completed"] | None,
        Query(description="Filter by authoritative session state."),
    ] = None,
    before_transaction_id: Annotated[
        int | None,
        Query(gt=0, le=2_147_483_647, description="Continue before this transaction ID."),
    ] = None,
) -> list[SessionObservation]:
    """Proxy a page of station sessions, optionally filtered by state."""
    params: dict[str, str | int] = {}
    if state is not None:
        params["state"] = state
    if before_transaction_id is not None:
        params["before_transaction_id"] = before_transaction_id
    try:
        async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
            response: httpx.Response = await client.get(
                url=f"/stations/{station_id}/sessions", params=params
            )
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="session service unavailable") from exc
    if not response.is_success:
        raise HTTPException(status_code=502, detail="session service failed")
    try:
        return SESSION_LIST.validate_json(response.content)
    except ValidationError as exc:
        raise HTTPException(
            status_code=502, detail="session service returned invalid data"
        ) from exc
