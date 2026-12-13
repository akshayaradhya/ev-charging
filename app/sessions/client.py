"""Gateway client for transactionally protected session-service operations."""

import logging
import os
from typing import Any
from uuid import uuid4

import httpx
from ocpp.exceptions import InternalError, PropertyConstraintViolationError

from common.logging import log_event

logger: logging.Logger = logging.getLogger("ev.gateway")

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
        for attempt in range(1, 3):
            try:
                response: httpx.Response = await client.request(
                    method=method, url=path, json=payload, headers={"Idempotency-Key": operation_id}
                )
            except httpx.RequestError as exc:
                log_event(
                    logger,
                    logging.WARNING,
                    "session.request_failed",
                    operation_id=operation_id,
                    attempt=attempt,
                    error_type=type(exc).__name__,
                )
                continue
            if response.status_code >= 500:
                log_event(
                    logger,
                    logging.WARNING,
                    "session.request_failed",
                    operation_id=operation_id,
                    attempt=attempt,
                    status_code=response.status_code,
                )
                continue
            if response.is_error:
                log_event(
                    logger,
                    logging.INFO,
                    "session.request_rejected",
                    operation_id=operation_id,
                    attempt=attempt,
                    status_code=response.status_code,
                )
                raise PropertyConstraintViolationError(description="session request rejected")
            body: dict[str, Any] = response.json()
            transaction_id: Any = body.get("transaction_id") if isinstance(body, dict) else None
            log_event(
                logger,
                logging.INFO,
                "session.request_succeeded",
                operation_id=operation_id,
                attempt=attempt,
                transaction_id=transaction_id if isinstance(transaction_id, int) else None,
            )
            return body
    log_event(logger, logging.WARNING, "session.outcome_unknown", operation_id=operation_id)
    raise InternalError(description="session service unavailable; outcome may be unknown")
