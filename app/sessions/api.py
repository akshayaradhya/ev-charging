"""Operator endpoints that proxy authoritative session views."""

from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import TypeAdapter, ValidationError

from app.sessions.client import SESSION_REQUEST_TIMEOUT_SECONDS, SESSION_SERVICE_URL
from app.sessions.models import ChargingTag, ChargingTagView, SessionObservation
from common.limits import OCPP_ID_TAG_MAX_LENGTH, POSTGRES_INTEGER_MAX

router: APIRouter = APIRouter()
SESSION_LIST: TypeAdapter[list[SessionObservation]] = TypeAdapter(list[SessionObservation])


@router.put(path="/charging-tags", response_model=ChargingTagView)
async def set_charging_tag(data: ChargingTag) -> ChargingTagView:
    """Create or update a local charging permission in the session service."""
    try:
        async with httpx.AsyncClient(
            base_url=SESSION_SERVICE_URL, timeout=SESSION_REQUEST_TIMEOUT_SECONDS
        ) as client:
            response: httpx.Response = await client.put(
                url="/charging-tags", json=data.model_dump(mode="json")
            )
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="tag update outcome unknown") from exc
    if response.status_code == 409:
        raise HTTPException(status_code=409, detail="charging tag version conflict")
    if response.is_error:
        raise HTTPException(status_code=502, detail="session service failed")
    try:
        return ChargingTagView.model_validate_json(json_data=response.content)
    except ValidationError as exc:
        raise HTTPException(
            status_code=502, detail="session service returned invalid data"
        ) from exc


@router.get(path="/charging-tags", response_model=ChargingTagView)
async def get_charging_tag(
    id_tag: Annotated[str, Query(min_length=1, max_length=OCPP_ID_TAG_MAX_LENGTH)],
) -> ChargingTagView:
    """Return the current local charging permission and version."""
    try:
        async with httpx.AsyncClient(
            base_url=SESSION_SERVICE_URL, timeout=SESSION_REQUEST_TIMEOUT_SECONDS
        ) as client:
            response: httpx.Response = await client.get(
                url="/charging-tags", params={"id_tag": id_tag}
            )
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="session service unavailable") from exc
    if response.status_code == 404:
        try:
            body: object = response.json()
        except ValueError as exc:
            raise HTTPException(status_code=502, detail="session service failed") from exc
        if isinstance(body, dict) and body.get("detail") == "charging tag not found":
            raise HTTPException(status_code=404, detail="charging tag not found")
        raise HTTPException(status_code=502, detail="session service failed")
    if response.is_error:
        raise HTTPException(status_code=502, detail="session service failed")
    try:
        return ChargingTagView.model_validate_json(json_data=response.content)
    except ValidationError as exc:
        raise HTTPException(
            status_code=502, detail="session service returned invalid data"
        ) from exc


@router.get(path="/sessions/{transaction_id}", response_model=SessionObservation)
async def get_session(transaction_id: int) -> SessionObservation:
    """Proxy the authoritative session view to an operator."""
    try:
        async with httpx.AsyncClient(
            base_url=SESSION_SERVICE_URL, timeout=SESSION_REQUEST_TIMEOUT_SECONDS
        ) as client:
            response: httpx.Response = await client.get(url=f"/sessions/{transaction_id}")
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="session service unavailable") from exc
    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="session not found")
    if not response.is_success:
        raise HTTPException(status_code=502, detail="session service failed")
    try:
        session: SessionObservation = SessionObservation.model_validate_json(response.content)
    except ValidationError as exc:
        raise HTTPException(
            status_code=502, detail="session service returned invalid data"
        ) from exc
    if session.transaction_id != transaction_id:
        raise HTTPException(status_code=502, detail="session service returned invalid data")
    return session


@router.get(path="/stations/{station_id}/sessions", response_model=list[SessionObservation])
async def list_sessions(
    station_id: UUID,
    state: Annotated[
        Literal["active", "completed"] | None,
        Query(description="Filter by authoritative session state."),
    ] = None,
    before_transaction_id: Annotated[
        int | None,
        Query(gt=0, le=POSTGRES_INTEGER_MAX, description="Continue before this transaction ID."),
    ] = None,
) -> list[SessionObservation]:
    """Proxy a page of station sessions, optionally filtered by state."""
    params: dict[str, str | int] = {}
    if state is not None:
        params["state"] = state
    if before_transaction_id is not None:
        params["before_transaction_id"] = before_transaction_id
    try:
        async with httpx.AsyncClient(
            base_url=SESSION_SERVICE_URL, timeout=SESSION_REQUEST_TIMEOUT_SECONDS
        ) as client:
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
