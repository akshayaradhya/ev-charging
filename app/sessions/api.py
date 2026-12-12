"""Operator endpoints that proxy authoritative session views."""

from typing import Any
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException

from app.sessions.client import SESSION_SERVICE_URL

router: APIRouter = APIRouter()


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


@router.get(path="/stations/{station_id}/sessions")
async def list_sessions(station_id: UUID) -> list[dict[str, Any]]:
    """List up to 100 recent sessions for a station through the operator API."""
    try:
        async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
            response: httpx.Response = await client.get(url=f"/stations/{station_id}/sessions")
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="session service unavailable") from exc
    if response.is_error:
        raise HTTPException(status_code=502, detail="session service failed")
    body: list[dict[str, Any]] = response.json()
    return body
