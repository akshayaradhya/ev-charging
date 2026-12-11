"""Gateway client for transactionally protected session-service operations."""

import os
from typing import Any
from uuid import uuid4

import httpx
from ocpp.exceptions import InternalError, PropertyConstraintViolationError

SESSION_SERVICE_URL: str = os.environ.get("SESSION_SERVICE_URL", "http://session:8001")


async def session_request(
    method: str, path: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Retry one internal request once using the same transactionally stored key.

    The key is generated per gateway call, so it cannot identify charger retries
    after a lost OCPP response or a reconnect.
    """
    operation_id: str = str(uuid4())
    async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
        for _ in range(2):
            try:
                response: httpx.Response = await client.request(
                    method=method, url=path, json=payload, headers={"Idempotency-Key": operation_id}
                )
            except httpx.RequestError:
                continue
            if response.status_code >= 500:
                continue
            if response.is_error:
                raise PropertyConstraintViolationError(description="session request rejected")
            body: dict[str, Any] = response.json()
            return body
    raise InternalError(description="session service unavailable; outcome may be unknown")
